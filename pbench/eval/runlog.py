from __future__ import annotations

"""One-pass extraction of ``decisions.jsonl`` audit records for aggregation.

``events.json`` carries only game-side telemetry (triggers, progress,
seen).  The audit trail ``decisions.jsonl`` additionally records model usage,
decision parsing, action results, notebook updates, and the terminal
state.  The runlog aggregates (outcome / usage / friction / memory) read
that trail through this module instead of ``SessionRecord``.
"""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RUN_LOG_NAME = "decisions.jsonl"


@dataclass(frozen=True)
class TokenUsageEvent:
    """One response or failed attempt, located on its observation's game clock."""

    game_time_seconds: float | None
    prompt_tokens: float | None
    completion_tokens: float | None
    failed: bool = False
    cost_usd: float | None = None


@dataclass(frozen=True)
class UsageLog:
    """Exact totals are unknown when usage or the audit trail is incomplete."""

    calls: int = 0
    prompt_tokens: float | None = 0.0
    cached_tokens: float | None = None  # None: endpoint never reported it
    completion_tokens: float | None = 0.0
    reasoning_tokens: float | None = None
    api_seconds: tuple[float, ...] = ()
    events: tuple[TokenUsageEvent, ...] = ()
    reported_prompt_tokens: float = 0.0
    reported_completion_tokens: float = 0.0
    reported_cached_tokens: float = 0.0
    reported_reasoning_tokens: float = 0.0
    cached_reported_calls: int = 0
    reasoning_reported_calls: int = 0
    missing_prompt_usage_calls: int = 0
    missing_completion_usage_calls: int = 0
    failed_attempts: int = 0
    unrecorded_response_count: int = 0
    invalid_record_count: int = 0
    trace_complete: bool = True
    cache_write_tokens: float | None = None
    reported_cache_write_tokens: float = 0.0
    cache_write_reported_calls: int = 0
    cost_usd: float | None = None
    reported_cost_usd: float = 0.0
    reported_failed_cost_usd: float = 0.0
    cost_reported_calls: int = 0
    cost_details: Mapping[str, float | None] = field(default_factory=dict)
    reported_cost_details: Mapping[str, float] = field(default_factory=dict)
    cost_details_reported_calls: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class FrictionLog:
    """Protocol-friction counters split by failure layer.

    ``parse_failures`` counts decisions whose envelope failed validation
    (layer 1); ``actions_rejected`` counts actions the harness validator
    refused (layer 2); ``feedback_*`` counts execution outcomes of
    accepted actions (layer 3, context — task difficulty, not friction).
    """

    decisions: int = 0
    parse_failures: int = 0
    parse_error_messages: tuple[str, ...] = ()
    actions_requested: int = 0
    actions_recorded: int = 0
    actions_rejected: int = 0
    rejected_reasons: tuple[str, ...] = ()
    feedback_completed: int = 0
    feedback_error: int = 0
    wasted_decisions: int = 0
    envelope_decisions: int | None = None
    transport_failed_decisions: int = 0


@dataclass(frozen=True)
class MemoryUpdateLog:
    """One accepted-or-not notebook update (``memory_update.report``)."""

    step: int
    update: str
    text_chars: int
    image_count: int
    truncated_chars: int
    dropped_images: int


@dataclass(frozen=True)
class MemoryLog:
    """Notebook configuration, per-update history, and ``run_end.memory``."""

    enabled: bool = False
    max_chars: int | None = None
    max_images: int | None = None
    updates: tuple[MemoryUpdateLog, ...] = ()
    end: Mapping[str, Any] | None = None


@dataclass
class RunLog:
    """Aggregation-ready view of one run directory's ``decisions.jsonl``."""

    run_dir: Path
    run_id: str | None = None
    run_identity_complete: bool = True
    map_id: str | None = None
    time_limit_seconds: float | None = None
    status: str | None = None
    stop_reason: str | None = None
    error_phase: str | None = None
    error_type: str | None = None
    error_category: str | None = None
    decisions: int = 0
    usage: UsageLog = field(default_factory=UsageLog)
    friction: FrictionLog = field(default_factory=FrictionLog)
    memory: MemoryLog = field(default_factory=MemoryLog)
    wall_elapsed_seconds: float | None = None
    model_api_seconds: float | None = None
    model_request_recovery_seconds: float | None = None
    game_time_seconds: float | None = None
    run_end_present: bool = False
    run_start_present: bool = False
    max_model_calls: int | None = None
    max_interactions: int | None = None
    interaction_count: int | None = None
    max_decisions: int | None = None
    model_call_count: int | None = None
    persistence_error: str | None = None
    model_error_categories: dict[str, int] = field(default_factory=dict)

    @property
    def model_response_seconds(self) -> float | None:
        """Complete responses, including invalid output; never failed requests."""
        if not self.usage.trace_complete or len(self.usage.api_seconds) != self.usage.calls:
            return None
        return sum(self.usage.api_seconds)


def load_run_log(run_dir: str | Path) -> RunLog | None:
    """Parse one run directory's ``decisions.jsonl``; ``None`` when absent."""

    run_dir = Path(run_dir)
    log_path = run_dir / RUN_LOG_NAME
    if not log_path.is_file():
        return None
    return parse_run_log(log_path, run_dir=run_dir)


def parse_run_log(log_path: str | Path, *, run_dir: Path | None = None) -> RunLog:
    """Stream one ``decisions.jsonl`` file into a :class:`RunLog`."""

    log = RunLog(run_dir=run_dir or Path(log_path).parent)

    calls = 0
    prompt_tokens = 0.0
    cached_reported_calls = 0
    cached_tokens = 0.0
    completion_tokens = 0.0
    reasoning_reported_calls = 0
    reasoning_tokens = 0.0
    api_seconds: list[float] = []
    frames: dict[tuple[int, int], float | None] = {}
    token_records: list[tuple[tuple[int, int] | None, float | None, float | None, bool, float | None]] = []
    missing_prompt = missing_completion = failed_attempts = invalid_records = 0
    expected_calls: int | None = None
    failed_steps: set[int] = set()
    response_steps: set[int] = set()
    decision_errors: dict[int, str] = {}
    cache_write_tokens = cost_usd = 0.0
    failed_cost_usd = 0.0
    cache_write_reported_calls = cost_reported_calls = 0
    cost_details: dict[str, float] = {}
    cost_details_reported_calls: dict[str, int] = {}

    decisions = 0
    parse_failures = 0
    parse_error_messages: list[str] = []
    actions_requested = 0
    actions_recorded = 0
    actions_rejected = 0
    rejected_reasons: list[str] = []
    feedback_completed = 0
    feedback_error = 0
    # Per decision: whether any executed (non-rejected) result entry landed.
    step_has_valid_action: dict[int, bool] = {}
    step_parse_failed: set[int] = set()

    memory_enabled = False
    memory_max_chars: int | None = None
    memory_max_images: int | None = None
    memory_updates: list[MemoryUpdateLog] = []

    with open(log_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                invalid_records += 1
                continue
            if not isinstance(record, Mapping):
                invalid_records += 1
                continue
            run_id = record.get("run_id")
            if not isinstance(run_id, str) or not run_id:
                log.run_identity_complete = False
            elif log.run_id is None:
                log.run_id = run_id
            elif run_id != log.run_id:
                log.run_identity_complete = False
            kind = record.get("type")
            if kind == 'model_error':
                category = str(record.get('error_category') or 'unknown')
                log.model_error_categories[category] = log.model_error_categories.get(category, 0) + 1

            if kind == "run_start":
                log.run_start_present = True
                log.map_id = record.get("map_id")
                log.max_model_calls = _optional_int(record.get("max_model_calls"))
                log.max_interactions = _optional_int(record.get("max_interactions"))
                log.max_decisions = _optional_int(record.get("max_decisions"))
                log.time_limit_seconds = _optional_float(
                    record.get("time_limit_seconds"))
                policy = record.get("observation_policy") or {}
                memory_enabled = bool(policy.get("memory_enabled"))
                memory_max_chars = _optional_int(policy.get("memory_max_chars"))
                memory_max_images = _optional_int(policy.get("memory_max_images"))
                notebook = record.get("memory_budget")
                if isinstance(notebook, Mapping):
                    memory_enabled = bool(notebook.get("enabled"))
                    memory_max_chars = _optional_int(notebook.get("max_chars"))
                    memory_max_images = _optional_int(notebook.get("max_images"))

            elif kind == "observation":
                frame = _frame_key(record.get("frame_ref"))
                if frame is not None:
                    timestamp = _nonnegative_number(record.get("game_time_seconds"))
                    # Conflicting timestamps for the same frame cannot be resolved.
                    if frame in frames and frames[frame] != timestamp:
                        frames[frame] = None
                    else:
                        frames[frame] = timestamp

            elif kind == "model_response":
                calls += 1
                response_steps.add(int(record.get("agent_step") or 0))
                raw_usage = record.get("usage")
                usage = raw_usage if isinstance(raw_usage, Mapping) else {}
                prompt = _nonnegative_number(usage.get("prompt_tokens"))
                completion = _nonnegative_number(usage.get("completion_tokens"))
                missing_prompt += prompt is None
                missing_completion += completion is None
                if prompt is not None:
                    prompt_tokens += prompt
                if completion is not None:
                    completion_tokens += completion
                cached = _usage_detail(usage, "prompt_tokens_details",
                                       "cached_tokens")
                if cached is not None:
                    cached_reported_calls += 1
                    cached_tokens += cached
                reasoning = _usage_detail(usage, "completion_tokens_details",
                                          "reasoning_tokens")
                if reasoning is not None:
                    reasoning_reported_calls += 1
                    reasoning_tokens += reasoning
                cache_write = _usage_detail(usage, "prompt_tokens_details",
                                            "cache_write_tokens")
                if cache_write is not None:
                    cache_write_reported_calls += 1
                    cache_write_tokens += cache_write
                cost = _nonnegative_number(usage.get("cost"))
                token_records.append((_frame_key(record.get("frame_ref")),
                                      prompt, completion, False, cost))
                if cost is not None:
                    cost_reported_calls += 1
                    cost_usd += cost
                details = usage.get("cost_details")
                if isinstance(details, Mapping):
                    for key, raw_value in details.items():
                        value = _nonnegative_number(raw_value)
                        if isinstance(key, str) and value is not None:
                            cost_details[key] = cost_details.get(key, 0.0) + value
                            cost_details_reported_calls[key] = (
                                cost_details_reported_calls.get(key, 0) + 1)
                seconds = _nonnegative_number(record.get("api_seconds"))
                if seconds is not None:
                    api_seconds.append(seconds)

            elif kind == "model_error" and record.get("response_complete") is not True:
                # Complete but invalid outputs were already counted by model_response.
                failed_attempts += 1
                failed_steps.add(int(record.get("agent_step") or 0))
                # Some providers report partial usage before blocking a stream.
                # Preserve those subtotals without treating it as a completed
                # return or claiming the failed request's total usage is known.
                diagnostic = record.get('diagnostics')
                diagnostic = diagnostic if isinstance(diagnostic, Mapping) else {}
                usage = diagnostic.get('usage')
                usage = usage if isinstance(usage, Mapping) else {}
                prompt = _nonnegative_number(usage.get('prompt_tokens'))
                completion = _nonnegative_number(usage.get('completion_tokens'))
                cost = _nonnegative_number(usage.get('cost'))
                prompt_tokens += prompt or 0.0
                completion_tokens += completion or 0.0
                cost_usd += cost or 0.0
                failed_cost_usd += cost or 0.0
                token_records.append((_frame_key(record.get("frame_ref")),
                                      prompt, completion, True, cost))

            elif kind == "agent_action":
                decisions += 1
                step = int(record.get("agent_step") or 0)
                error = record.get("parse_error")
                if error:
                    decision_errors[step] = str(error)

            elif kind == "action_result":
                batch = record.get("action") or {}
                actions = batch.get("actions")
                if isinstance(actions, list):
                    actions_requested += len(actions)
                results = record.get("result") or []
                actions_recorded += len(results)
                step = int(record.get("agent_step") or 0)
                step_has_valid_action.setdefault(step, False)
                for item in results:
                    if item.get("rejected"):
                        actions_rejected += 1
                        rejected_reasons.append(str(item.get("reason", "")))
                    else:
                        step_has_valid_action[step] = True
                public_feedback = record.get("action_feedback")
                if isinstance(public_feedback, Mapping):
                    feedback_items = [item.get("execution") or {}
                                      for item in public_feedback.get("last_actions") or []]
                else:
                    feedback_items = record.get("feedback") or []
                for feedback in feedback_items:
                    status = feedback.get("status")
                    if status == "completed":
                        feedback_completed += 1
                    elif status == "error":
                        feedback_error += 1

            elif kind == "memory_update":
                report = record.get("report") or {}
                memory_updates.append(MemoryUpdateLog(
                    step=int(record.get("agent_step") or 0),
                    update=str(report.get("update", "")),
                    text_chars=int(report.get("text_chars") or 0),
                    image_count=int(report.get("image_count") or 0),
                    truncated_chars=int(report.get("text_truncated_chars") or 0),
                    dropped_images=len(report.get("dropped_images") or []),
                ))

            elif kind == "run_end":
                log.run_end_present = True
                log.status = record.get("status")
                log.stop_reason = record.get("stop_reason")
                error = record.get("error")
                if isinstance(error, Mapping):
                    log.error_phase = error.get("phase")
                    log.error_type = error.get("type")
                    log.error_category = error.get("category")
                log.decisions = int(record.get("agent_step") or decisions)
                log.interaction_count = _optional_int(record.get("interaction_count"))
                expected_calls = _optional_int(record.get("model_call_count"))
                log.model_call_count = expected_calls
                log.persistence_error = record.get("persistence_error")
                log.wall_elapsed_seconds = _optional_float(
                    record.get("wall_elapsed_seconds"))
                log.model_api_seconds = _optional_float(
                    record.get("model_api_seconds"))
                log.model_request_recovery_seconds = _nonnegative_number(record.get(
                    "model_request_recovery_seconds", record.get("model_inference_seconds")))
                log.game_time_seconds = _optional_float(
                    record.get("game_time_seconds"))
                log.memory = MemoryLog(
                    enabled=memory_enabled,
                    max_chars=memory_max_chars,
                    max_images=memory_max_images,
                    updates=tuple(memory_updates),
                    end=record.get("memory"),
                )

    if log.decisions == 0:
        log.decisions = decisions
    if log.memory.end is None:
        log.memory = MemoryLog(
            enabled=memory_enabled,
            max_chars=memory_max_chars,
            max_images=memory_max_images,
            updates=tuple(memory_updates),
            end=None,
        )
    # A decision is wasted when its envelope never parsed (it never reached
    # the executor) or when every result entry was rejected.
    transport_steps = failed_steps - response_steps
    step_parse_failed = set(decision_errors) - transport_steps
    parse_failures = len(step_parse_failed)
    parse_error_messages = [decision_errors[step] for step in sorted(step_parse_failed)]
    wasted = len(step_parse_failed | (set(decision_errors) & transport_steps) | {
        step for step, valid in step_has_valid_action.items() if not valid})
    unrecorded = max(0, (expected_calls or 0) - calls,
                     (log.decisions - calls - len(failed_steps))
                     if log.max_interactions is None else 0)
    normal_statuses = {"completed", "time_limit", "decision_limit", "model_call_limit", "interaction_limit",
                       "agent_error", "human_stop", "stopped"}
    trace_complete = (log.run_end_present and log.status in normal_statuses
                      and not invalid_records and not unrecorded
                      and (expected_calls is None or expected_calls == calls))
    log.usage = UsageLog(
        calls=calls,
        prompt_tokens=(prompt_tokens if trace_complete and not missing_prompt
                       and not failed_attempts else None),
        cached_tokens=(cached_tokens if trace_complete and not failed_attempts
                       and cached_reported_calls == calls else None),
        completion_tokens=(completion_tokens if trace_complete and not missing_completion
                           and not failed_attempts else None),
        reasoning_tokens=(reasoning_tokens if trace_complete and not failed_attempts
                          and reasoning_reported_calls == calls else None),
        api_seconds=tuple(api_seconds),
        events=tuple(TokenUsageEvent(frames.get(frame), prompt, completion, failed, cost)
                     for frame, prompt, completion, failed, cost in token_records),
        reported_prompt_tokens=prompt_tokens,
        reported_completion_tokens=completion_tokens,
        reported_cached_tokens=cached_tokens,
        reported_reasoning_tokens=reasoning_tokens,
        cached_reported_calls=cached_reported_calls,
        reasoning_reported_calls=reasoning_reported_calls,
        missing_prompt_usage_calls=missing_prompt,
        missing_completion_usage_calls=missing_completion,
        failed_attempts=failed_attempts,
        unrecorded_response_count=unrecorded,
        invalid_record_count=invalid_records,
        trace_complete=trace_complete,
        cache_write_tokens=(cache_write_tokens if trace_complete
                            and not failed_attempts
                            and cache_write_reported_calls == calls else None),
        reported_cache_write_tokens=cache_write_tokens,
        cache_write_reported_calls=cache_write_reported_calls,
        cost_usd=(cost_usd if trace_complete and not failed_attempts
                  and cost_reported_calls == calls else None),
        reported_cost_usd=cost_usd,
        reported_failed_cost_usd=failed_cost_usd,
        cost_reported_calls=cost_reported_calls,
        cost_details={key: (value if trace_complete and not failed_attempts
                            and cost_details_reported_calls[key] == calls else None)
                      for key, value in cost_details.items()},
        reported_cost_details=cost_details,
        cost_details_reported_calls=cost_details_reported_calls,
    )
    log.friction = FrictionLog(
        decisions=decisions,
        parse_failures=parse_failures,
        parse_error_messages=tuple(parse_error_messages),
        actions_requested=actions_requested,
        actions_recorded=actions_recorded,
        actions_rejected=actions_rejected,
        rejected_reasons=tuple(rejected_reasons),
        feedback_completed=feedback_completed,
        feedback_error=feedback_error,
        wasted_decisions=wasted,
        envelope_decisions=decisions - len(set(decision_errors) & transport_steps),
        transport_failed_decisions=len(set(decision_errors) & transport_steps),
    )
    return log


def _nonnegative_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _frame_key(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, Mapping):
        return None
    life, step = value.get("life_id"), value.get("env_step")
    if type(life) is int and type(step) is int and life >= 0 and step >= 0:
        return life, step
    return None


def _usage_detail(
    usage: Mapping[str, Any],
    section: str,
    key: str,
) -> float | None:
    details = usage.get(section)
    if isinstance(details, Mapping):
        value = details.get(key)
        return _nonnegative_number(value)
    return None


def _optional_float(value: Any) -> float | None:
    return _nonnegative_number(value)


def _optional_int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None
