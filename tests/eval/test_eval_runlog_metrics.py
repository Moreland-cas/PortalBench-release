"""Tests for decisions.jsonl-based aggregates (outcome / usage / friction / memory)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pbench.eval.aggregates.friction import (
    _bucket_parse_error,
    _bucket_rejected_reason,
    summarize_friction,
)
from pbench.eval.aggregates.memory import summarize_memory
from pbench.eval.aggregates.outcome import summarize_outcome
from pbench.eval.aggregates.usage import summarize_usage
from pbench.eval.evaluate_multiple import summarize_evaluations
from pbench.eval.runlog import load_run_log
from pbench.eval.types import RunEvaluation

def _write_run_log(run_dir: Path, records: list[dict]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "decisions.jsonl"
    log_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    return log_path


def _sample_records() -> list[dict]:
    return [
        {
            "type": "run_start",
            "map_id": "1/2",
            "time_limit_seconds": 300.0,
            "observation_policy": {
                "memory_enabled": True,
                "memory_max_chars": 500,
                "memory_max_images": 2,
            },
        },
        {
            "type": "model_response",
            "api_seconds": 8.0,
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 100,
                "prompt_tokens_details": {"cached_tokens": 400},
                "completion_tokens_details": {"reasoning_tokens": 60},
            },
        },
        {
            "type": "model_response",
            "api_seconds": 4.0,
            "usage": {"prompt_tokens": 500, "completion_tokens": 50},
        },
        {
            "type": "agent_action",
            "agent_step": 1,
        },
        {
            "type": "action_result",
            "agent_step": 1,
            "action": {"actions": [{"name": "wait"}, {"name": "wait"}]},
            "result": [{"rejected": True, "reason": (
                "invalid high-level action: bbox_label 1 has prop_class "
                "'prop_testchamber_door'; expected one of [...]")}],
            "feedback": [{"status": "rejected", "detail": "no"}],
        },
        {
            "type": "agent_action",
            "agent_step": 2,
            "parse_error": "invalid action degrees: '90' is not of type 'number'",
        },
        {
            "type": "memory_update",
            "agent_step": 1,
            "report": {
                "update": "accepted",
                "text_chars": 100,
                "image_count": 1,
                "text_truncated_chars": 0,
                "dropped_images": [],
            },
        },
        {
            "type": "memory_update",
            "agent_step": 2,
            "report": {
                "update": "kept_previous",
                "text_chars": 250,
                "image_count": 2,
                "text_truncated_chars": 10,
                "dropped_images": ["life0_step3"],
            },
        },
        {
            "type": "run_end",
            "status": "agent_error",
            "stop_reason": "agent_error",
            "agent_step": 2,
            "error": {"phase": "infer_action", "type": "JSONDecodeError"},
            "wall_elapsed_seconds": 120.0,
            "model_api_seconds": 100.0,
            "game_time_seconds": 60.0,
            "memory": {
                "enabled": True,
                "updates": 2,
                "kept_previous": 1,
                "truncated_updates": 1,
                "dropped_images_total": 1,
                "final_text_chars": 250,
                "final_image_count": 2,
            },
        },
    ]


def test_load_run_log_parses_all_families(tmp_path: Path) -> None:
    _write_run_log(tmp_path, _sample_records())
    log = load_run_log(tmp_path)

    assert log is not None
    assert log.map_id == "1/2"
    assert log.time_limit_seconds == 300.0
    assert log.status == "agent_error"
    assert log.error_phase == "infer_action"
    assert log.error_type == "JSONDecodeError"
    assert log.decisions == 2
    assert log.wall_elapsed_seconds == 120.0

    assert log.usage.calls == 2
    assert log.usage.prompt_tokens == 1500
    assert log.usage.cached_tokens is None
    assert log.usage.reported_cached_tokens == 400
    assert log.usage.completion_tokens == 150
    assert log.usage.reasoning_tokens is None
    assert log.usage.reported_reasoning_tokens == 60
    assert log.usage.api_seconds == (8.0, 4.0)

    assert log.friction.parse_failures == 1
    assert log.friction.actions_requested == 2
    assert log.friction.actions_recorded == 1
    assert log.friction.actions_rejected == 1
    assert log.friction.decisions == 2
    # Step 1 was fully rejected, step 2 never parsed: both wasted.
    assert log.friction.wasted_decisions == 2

    assert log.memory.enabled
    assert log.memory.max_chars == 500
    assert log.memory.max_images == 2
    assert [update.step for update in log.memory.updates] == [1, 2]
    assert log.memory.end is not None


def test_load_run_log_absent_returns_none(tmp_path: Path) -> None:
    assert load_run_log(tmp_path) is None


def test_usage_null_detail_fields_when_unreported(tmp_path: Path) -> None:
    records = _sample_records()
    records[1]["usage"] = {"prompt_tokens": 10, "completion_tokens": 1}
    records.pop(2)  # drop the second response entirely
    _write_run_log(tmp_path, records)
    log = load_run_log(tmp_path)

    assert log is not None
    assert log.usage.cached_tokens is None
    assert log.usage.reasoning_tokens is None


def test_summarize_outcome(tmp_path: Path) -> None:
    _write_run_log(tmp_path, _sample_records())
    log = load_run_log(tmp_path)
    summary = summarize_outcome([log])

    assert summary["status_counts"] == {"agent_error": 1}
    assert summary["status_rate"] == {"agent_error": 1.0}
    assert summary["agent_error_types"] == {"JSONDecodeError": 1}
    assert summary["median_decisions"] == 2.0


def test_summarize_usage(tmp_path: Path) -> None:
    _write_run_log(tmp_path, _sample_records())
    log = load_run_log(tmp_path)
    summary = summarize_usage([log])

    assert summary["calls_per_run"]["mean"] == 2.0
    assert summary["prompt_tokens_per_run"]["mean"] == 1500.0
    assert summary["cached_fraction"] is None
    assert summary["reasoning_fraction"] is None
    assert summary["cached_usage"]["reported_fraction"] == 0.5
    assert summary["reasoning_usage"]["reported_fraction"] == 0.5
    assert summary["decision_latency_seconds"]["p50"] == 4.0
    assert summary["decision_latency_seconds"]["p95"] == 8.0


def test_friction_buckets_cover_real_messages(tmp_path: Path) -> None:
    assert _bucket_parse_error(
        "invalid action degrees: 180 is greater than the maximum of 179"
    ) == "argument_range"
    assert _bucket_parse_error(
        "invalid action degrees: '90' is not of type 'number'"
    ) == "type_error"
    assert _bucket_parse_error(
        "invalid action : Additional properties are not allowed "
        "('images' was unexpected)"
    ) == "extra_fields"
    assert _bucket_parse_error(
        "invalid action actions.0: {'name': 'level_view'} is not valid "
        "under any of the given schemas"
    ) == "unknown_action"
    assert _bucket_parse_error("action batch exceeds max_actions=1") == "batch_limit"
    assert _bucket_parse_error(
        "The VLM response does not contain an action.") == "no_action"
    assert _bucket_parse_error(
        "missing arguments for approach_and_press_button: ['bbox_label']"
    ) == "missing_arguments"

    assert _bucket_rejected_reason(
        "invalid high-level action: bbox_label 1 has prop_class "
        "'prop_testchamber_door'; expected one of ['prop_floor_button']"
    ) == "prop_class_mismatch"
    assert _bucket_rejected_reason(
        "invalid high-level action: bbox_label 1 is not present in the "
        "latest segmentation"
    ) == "label_not_in_view"
    assert _bucket_rejected_reason(
        "invalid high-level action: no JSON object in console output: X"
    ) == "console_error"


def test_summarize_friction(tmp_path: Path) -> None:
    _write_run_log(tmp_path, _sample_records())
    log = load_run_log(tmp_path)
    summary = summarize_friction([log])

    assert summary["decisions"] == 2
    assert summary["envelope_parse_failures"] == 1
    assert summary["envelope_validity_rate"] == 0.5
    assert summary["parse_failure_buckets"] == {"type_error": 1}
    assert summary["actions_rejected"] == 1
    assert summary["rejected_buckets"] == {"prop_class_mismatch": 1}
    # The wait/wait tail after the rejection counts as skipped.
    assert summary["actions_skipped"] == 1
    assert summary["wasted_decisions"] == 2


def test_summarize_memory(tmp_path: Path) -> None:
    _write_run_log(tmp_path, _sample_records())
    log = load_run_log(tmp_path)
    summary = summarize_memory([log])

    assert summary["n_enabled"] == 1
    assert summary["budget_chars"] == 500
    assert summary["budget_utilization_chars"] == 0.5
    assert summary["budget_utilization_images"] == 1.0
    assert summary["churn_chars_per_update"] == 150.0
    assert summary["truncated_updates_total"] == 1.0
    assert len(summary["evolution"]) == 10
    # Two decisions: step 1 falls in the middle decile, step 2 in the last.
    assert summary["evolution"][5]["mean_text_chars"] == 100.0
    assert summary["evolution"][9]["mean_text_chars"] == 250.0


def _run_evaluation(run_dir: Path, *, map_id: str = "1/2") -> RunEvaluation:
    return RunEvaluation(
        run_id="x",
        map_id=map_id,
        session_path=run_dir / "events.json",
        records={
            "run": {"metadata": {"time_limit_seconds": 300.0}},
            "progress": {"metrics": {"max_normalized": 0.5}},
        },
    )


def test_summarize_evaluations_merges_runlog_blocks(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-1"
    _write_run_log(run_dir, _sample_records())
    summary = summarize_evaluations([_run_evaluation(run_dir)])

    for block in ("outcome", "usage", "friction", "memory"):
        assert block in summary
    assert summary["outcome"]["status_counts"] == {"agent_error": 1}
    assert summary["usage"]["calls_per_run"]["mean"] == 2.0
    # The run's own 300s limit joins the default progress checkpoints.
    assert "progress@300s" in summary["progress"]


def test_summarize_evaluations_without_run_log_keeps_shape(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-1"
    run_dir.mkdir()
    summary = summarize_evaluations([_run_evaluation(run_dir)])

    for block in ("task", "effort", "penalty", "progress"):
        assert block in summary
    for block in ("outcome", "usage", "friction", "memory"):
        assert block not in summary


def test_summarize_evaluations_drops_map_mismatch(tmp_path: Path) -> None:
    run_dir = tmp_path / "run-1"
    _write_run_log(run_dir, _sample_records())
    summary = summarize_evaluations([_run_evaluation(run_dir, map_id="other/9")])

    assert "outcome" not in summary
