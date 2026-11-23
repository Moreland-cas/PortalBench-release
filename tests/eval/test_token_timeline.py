"""Token accounting regressions for sparse game-time deltas and missing data."""

import json
from pathlib import Path

import pytest

from pbench.eval.aggregates.tokens import cumulative_token_curve, summarize_token_timeline
from pbench.eval.aggregates.usage import summarize_usage
from pbench.eval.evaluate_multiple import summarize_evaluations
from pbench.eval.runlog import load_run_log
from pbench.eval.types import RunEvaluation


def _frame(life=0, step=0):
    return {"life_id": life, "env_step": step}


def _observation(t, *, life=0, step=0):
    return {"type": "observation", "frame_ref": _frame(life, step),
            "game_time_seconds": t}


def _response(prompt, completion, *, life=0, step=0):
    return {"type": "model_response", "frame_ref": _frame(life, step),
            "agent_step": step + 1, "response_complete": True,
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                      "prompt_tokens_details": {"cached_tokens": 4},
                      "completion_tokens_details": {"reasoning_tokens": 2}}}


def _write(path, records, *, status="time_limit", end=True):
    path.mkdir(parents=True, exist_ok=True)
    responses = sum(record.get("type") == "model_response" for record in records)
    payload = [{"type": "run_start", "map_id": path.name, "time_limit_seconds": 300},
               *records]
    if end:
        payload.append({"type": "run_end", "status": status,
                        "model_call_count": responses, "agent_step": responses})
    (path / "decisions.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in payload), encoding="utf-8")
    return load_run_log(path)


def _evaluate(path, total):
    return RunEvaluation(path.name, path.name, path / "events.json", {
        "run": {"metadata": {"time_limit_seconds": 300}},
        "progress": {"metrics": {"max_prefix": 0, "max_normalized": 0},
                     "metadata": {"total": total}, "series": {"time_curve": []}},
    })


def test_sparse_deltas_pool_runs_and_lives_without_weighting_or_double_counting(tmp_path):
    a = _write(tmp_path / "a", [
        _observation(0), _response(100, 10),
        _observation(12.5, life=1), _response(50, 5, life=1),
        _response(20, 2, life=1),  # Same paused frame, another complete return.
        {"type": "model_error", "response_complete": True, "error_category": "invalid_json"},
    ])
    b = _write(tmp_path / "b", [_observation(0), _response(200, 20)])
    summary = summarize_evaluations([_evaluate(a.run_dir, 3), _evaluate(b.run_dir, 7)])
    timeline = summary["usage"]["token_timeline"]
    assert timeline["n"] == summary["progress"]["n"] == 2
    assert timeline["complete"] is True
    assert [event["t"] for event in timeline["events"]] == [0, 12.5]
    assert [event["reported_input_tokens"] for event in timeline["events"]] == [300, 70]
    assert timeline["coverage"]["failed_attempts"] == 0
    curve = cumulative_token_curve(timeline)
    assert curve == {"times": [0, 12.5, 300], "input_tokens": [300, 370, 370],
                     "output_tokens": [30, 37, 37], "total_tokens": [330, 407, 407],
                     "complete": True}
    # No cached/reasoning double count, no 1800s default extrapolation.
    assert sum(log.usage.prompt_tokens for log in (a, b)) == curve["input_tokens"][-1]
    assert json.loads(json.dumps(summary))["usage"]["token_timeline"] == timeline


def test_timeline_deltas_can_be_concatenated_before_one_final_prefix_sum(tmp_path):
    a = _write(tmp_path / "a", [_observation(10), _response(10, 1)])
    b = _write(tmp_path / "b", [_observation(5), _response(20, 2),
                               _observation(10, step=1), _response(30, 3, step=1)])
    together = summarize_token_timeline([a, b], budget_seconds=300)
    merged = {**together, "events": [
        *summarize_token_timeline([a], budget_seconds=300)["events"],
        *summarize_token_timeline([b], budget_seconds=300)["events"],
    ]}
    assert cumulative_token_curve(merged) == cumulative_token_curve(together)


def test_missing_usage_invalidates_only_affected_series_from_that_time(tmp_path):
    log = _write(tmp_path / "run", [_observation(0), _response(100, 10),
                                    _observation(10, step=1), _response(50, None, step=1)])
    assert log.usage.prompt_tokens == 150
    assert log.usage.completion_tokens is None
    usage = summarize_usage([log])
    assert usage["input_tokens_total"] == 150
    assert usage["output_tokens_total"] is None
    assert usage["completion_tokens_per_run"] is None
    assert usage["reported_output_tokens"] == 10
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert timeline["coverage"]["missing_output_usage_calls"] == 1
    curve = cumulative_token_curve(timeline)
    assert curve["input_tokens"] == [100, 150, 150]
    assert curve["output_tokens"] == [10, None, None]
    assert curve["total_tokens"] == [110, None, None]
    assert curve["complete"] is False


def test_transport_attempt_is_unknown_even_if_retry_succeeds(tmp_path):
    log = _write(tmp_path / "run", [_observation(0), _response(100, 10),
        _observation(20, step=1),
        {"type": "model_error", "frame_ref": _frame(step=1), "agent_step": 2,
         "response_complete": False, "recovery": "retry"},
        _response(50, 5, step=1),
    ])
    assert log.usage.calls == 2
    assert log.usage.prompt_tokens is None
    assert log.usage.reported_prompt_tokens == 150
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert timeline["coverage"]["failed_attempts"] == 1
    assert cumulative_token_curve(timeline)["total_tokens"] == [110, None, None]


def test_missing_frame_is_not_guessed_from_previous_observation(tmp_path):
    log = _write(tmp_path / "run", [_observation(10), _response(100, 10, step=99)])
    assert log.usage.prompt_tokens == 100  # Known quantity, unknown location.
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert timeline["events"] == []
    assert timeline["untimed"]["reported_input_tokens"] == 100
    assert timeline["coverage"]["untimed_responses"] == 1
    assert cumulative_token_curve(timeline)["total_tokens"] == [None, None]


def test_frame_join_is_independent_of_record_order(tmp_path):
    log = _write(tmp_path / "run", [_response(100, 10), _observation(12.5)])
    assert log.usage.events[0].game_time_seconds == 12.5


def test_plot_clips_budget_without_discarding_later_additive_events(tmp_path):
    log = _write(tmp_path / "run", [_observation(0), _response(100, 10),
                                    _observation(500, step=1), _response(None, 5, step=1)])
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert len(timeline["events"]) == 2
    assert timeline["complete"] is False
    assert cumulative_token_curve(timeline) == {
        "times": [0, 300], "input_tokens": [100, 100], "output_tokens": [10, 10],
        "total_tokens": [110, 110], "complete": True,
    }


def test_missing_logs_remain_in_the_progress_cohort(tmp_path):
    _write(tmp_path / "a", [_observation(0), _response(100, 10)])
    summary = summarize_evaluations([_evaluate(tmp_path / "a", 3),
                                     _evaluate(tmp_path / "missing", 7)])
    timeline = summary["usage"]["token_timeline"]
    assert timeline["n"] == summary["progress"]["n"] == 2
    assert timeline["n_with_logs"] == 1
    assert timeline["coverage"]["missing_run_logs"] == 1
    assert cumulative_token_curve(timeline)["input_tokens"] == [None, None]
    all_missing = summarize_evaluations([_evaluate(tmp_path / "missing", 7)])
    assert all_missing["usage"]["token_timeline"]["coverage"]["missing_run_logs"] == 1


@pytest.mark.parametrize("status,end", [("environment_error", True), ("time_limit", False)])
def test_infrastructure_and_missing_end_do_not_create_normal_plateaus(tmp_path, status, end):
    log = _write(tmp_path / "run", [_observation(0), _response(100, 10)], status=status, end=end)
    assert log.usage.trace_complete is False
    assert log.usage.prompt_tokens is None
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert timeline["coverage"]["incomplete_trace_runs"] == 1
    assert cumulative_token_curve(timeline)["total_tokens"] == [None, None]


@pytest.mark.parametrize("value", [None, True, -1, float("nan"), float("inf"), "12"])
def test_unreported_or_invalid_tokens_are_not_zero(tmp_path, value):
    log = _write(tmp_path / "run", [_observation(0), _response(value, 10)])
    assert log.usage.prompt_tokens is None
    assert log.usage.missing_prompt_usage_calls == 1


def test_legacy_model_calls_without_response_records_are_unknown(tmp_path):
    log = _write(tmp_path / "run", [{"type": "agent_action", "agent_step": 1}])
    assert log.usage.unrecorded_response_count == 1
    assert log.usage.prompt_tokens is None
    assert log.usage.trace_complete is False


def test_corrupt_audit_line_marks_totals_and_curve_incomplete(tmp_path):
    log = _write(tmp_path / "run", [_observation(0), _response(100, 10)])
    with (log.run_dir / "decisions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{corrupt\n")
    log = load_run_log(log.run_dir)
    assert log.usage.invalid_record_count == 1
    assert log.usage.prompt_tokens is None
    assert summarize_token_timeline([log], budget_seconds=300)["complete"] is False


def test_reported_zero_and_normal_run_without_model_calls_remain_zero(tmp_path):
    for records in ([_observation(0), _response(0, 0)], []):
        log = _write(tmp_path / "run", records)
        timeline = summarize_token_timeline([log], budget_seconds=300)
        assert log.usage.prompt_tokens == 0
        assert cumulative_token_curve(timeline) == {
            "times": [0, 300], "input_tokens": [0, 0], "output_tokens": [0, 0],
            "total_tokens": [0, 0], "complete": True,
        }


def test_cohort_evaluation_preserves_sparse_token_timeline(tmp_path, monkeypatch):

    path = tmp_path / "data" / "run_data" / "suite" / "native-m-2026-x"
    log = _write(path, [_observation(0), _response(100, 10)])
    spec = {"map_id": log.map_id, "progress": [{"index": 1}, {"index": 2}]}
    monkeypatch.setattr("pbench.eval.session_loader.load_yaml_map_spec", lambda map_id: spec)
    session = {"schema_version": 4,
               "run": {"run_id": "r", "map_id": log.map_id, "time_limit_seconds": 300},
               "lives": [{"life_id": 0, "time_end": 300, "events": [
                   {"event_type": "progress", "progress_id": "1", "game_time": 10}]}]}
    (path / "events.json").write_text(json.dumps(session), encoding="utf-8")
    from pbench.eval.evaluate_multiple import evaluate_multiple_runs
    evaluated = evaluate_multiple_runs([path], expected_map_runs=1)
    saved = {"summary": evaluated["summary"], "n_runs": len(evaluated["runs"])}
    timeline = saved["summary"]["usage"]["token_timeline"]
    assert saved["summary"]["progress"]["final_progress"] == 0.5
    assert timeline["n"] == saved["n_runs"] == 1
    assert cumulative_token_curve(timeline)["total_tokens"] == [110, 110]
    assert "progress_per_mtok_input" not in saved["summary"]["usage"]
