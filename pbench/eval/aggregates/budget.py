"""Configured budgets and terminal reasons, independent of task scores."""
from __future__ import annotations

from collections import Counter
from typing import Sequence

from pbench.eval.runlog import RunLog
from pbench.eval.aggregates.usage import _distribution


INFRASTRUCTURE_STATUSES = frozenset({
    "setup_error", "config_error", "environment_error", "internal_error", "model_service_error",
    "job_timeout", "batch_timeout", "worker_error", "missing", "no_run_end", "interrupted",
})


def run_budget(log: RunLog) -> dict:
    reason = log.stop_reason or log.status or "no_run_end"
    category = ("infrastructure_error" if reason in INFRASTRUCTURE_STATUSES else
                "model_error" if reason == "agent_error" else reason)
    calls = log.model_call_count if log.model_call_count is not None else log.usage.calls
    def ratio(value, limit):
        return value / limit if value is not None and limit is not None and limit > 0 else None
    return {"game_time_seconds": log.game_time_seconds,
            "time_limit_seconds": log.time_limit_seconds,
            "interaction_count": log.interaction_count, "max_interactions": log.max_interactions,
            "interaction_utilization": ratio(log.interaction_count, log.max_interactions) if log.run_end_present else None,
            "completed_model_calls": calls, "max_model_calls": log.max_model_calls,
            "decisions": log.decisions, "max_decisions": log.max_decisions,
            "game_time_utilization": ratio(log.game_time_seconds, log.time_limit_seconds),
            "model_call_utilization": ratio(calls, log.max_model_calls) if log.run_end_present else None,
            "decision_utilization": ratio(log.decisions, log.max_decisions) if log.run_end_present else None,
            "stop_reason": reason, "termination_category": category}


def summarize_budget(logs: Sequence[RunLog]) -> dict:
    rows = [run_budget(log) for log in logs]
    reasons = Counter(row["stop_reason"] for row in rows)
    categories = Counter(row["termination_category"] for row in rows)
    return {"n": len(logs), "stop_reason_counts": dict(sorted(reasons.items())),
            "termination_counts": dict(sorted(categories.items())),
            "termination_rates": {key: value / len(logs) for key, value in sorted(categories.items())},
            **{field: _distribution([row[field] for row in rows if row[field] is not None])
               for field in ("game_time_utilization", "interaction_utilization", "model_call_utilization", "decision_utilization")}}
