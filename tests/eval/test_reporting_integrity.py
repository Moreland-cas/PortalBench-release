"""End-to-end reporting on planned budgets, incomplete logs and call progress."""
import json
from pathlib import Path

import pytest

from pbench.eval.evaluate_one import evaluate_memory_run
from pbench.eval.evaluate_multiple import summarize_evaluations
from pbench.eval.runlog import load_run_log
from pbench.eval.aggregates.friction import summarize_friction
from pbench.eval.aggregates.progress import summarize_progress
from pbench.experiments.results import _flatten_run


def _run(path, *, total=3, calls=2, progress_call=2, usage=True, ended=True, status="model_call_limit"):
    path.mkdir(parents=True, exist_ok=True)
    records = [{"type": "run_start", "map_id": path.name, "time_limit_seconds": 300,
                "max_model_calls": 300, "max_decisions": 500},
               {"type": "observation", "frame_ref": {"life_id": 0, "env_step": 0},
                "game_time_seconds": 0}]
    for i in range(calls):
        records.append({"type": "model_response", "agent_step": i + 1,
                        "frame_ref": {"life_id": 0, "env_step": 0},
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.01} if usage else None})
    if ended:
        records.append({"type": "run_end", "status": status, "stop_reason": status,
                        "model_call_count": calls, "agent_step": calls, "game_time_seconds": 12})
    (path / "decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return evaluate_memory_run(
        session_payload={"schema_version": 4,
                         "run": {"run_id": path.name, "map_id": path.name, "time_limit_seconds": 300},
                         "lives": [{"life_id": 0, "events": [
                             {"event_type": "progress", "progress_id": "1", "game_time": 10,
                              "completed_model_calls": progress_call}]}]},
        map_spec={"map_id": path.name, "progress": [{"index": i} for i in range(1, total + 1)]},
        session_path=path / "events.json")


def test_complete_cohort_reports_budget_cost_integrity_and_weighted_call_curve(tmp_path):
    a = _run(tmp_path / "a", total=3, calls=2, progress_call=2)
    b = _run(tmp_path / "b", total=7, calls=1, progress_call=1)
    s = summarize_evaluations([a, b])
    assert s["progress"]["curve"]["times"][-1] == 300
    assert "progress@1800s" not in s["progress"]
    assert s["progress"]["final_progress"] == 0.2
    assert s["integrity"]["complete"]
    assert s["usage"]["cost_usd_total"] == pytest.approx(0.03)
    assert s["usage"]["cost_usage"]["reported_fraction"] == 1
    assert s["budget"]["termination_counts"] == {"model_call_limit": 2}
    assert s["budget"]["game_time_utilization"]["mean"] == 12 / 300
    assert s["budget"]["model_call_utilization"]["mean"] == 1.5 / 300
    calls = s["call_progress"]
    assert calls["n"] == 2 and calls["total_milestones"] == 10
    assert calls["complete"] and calls["progress@300calls"] == 0.2
    curve = dict(zip(calls["curve"]["calls"], calls["curve"]["mean"]))
    assert curve[0] == 0 and curve[1] == 0.1 and curve[2] == 0.2
    row = _flatten_run({"map_id": "a", "records": a.records}, load_run_log(tmp_path / "a"))
    assert row["cost_usd"] == 0.02 and row["budget"]["model_call_utilization"] == 2 / 300
    assert row["progress_call_curve"] == [{"t": 2, "prefix": 1}]
    json.dumps(s, allow_nan=False)


@pytest.mark.parametrize("limit", [60, 300, 600, 1200])
def test_progress_uses_configured_cap_and_clips_even_explicit_checkpoints(tmp_path, limit):
    run = _run(tmp_path / "run")
    run.records["run"]["metadata"]["time_limit_seconds"] = limit
    s = summarize_progress([run], budgets=(60, 600, 1800))
    assert s["curve"]["times"][-1] == limit
    assert all(float(k.removeprefix("progress@").removesuffix("s")) <= limit
               for k in s if k.startswith("progress@"))


def test_missing_runs_and_logs_stay_in_audit_and_do_not_claim_complete_cost(tmp_path):
    a = _run(tmp_path / "a")
    b = _run(tmp_path / "b", ended=False)
    s = summarize_evaluations([a, b], expected_map_runs=3)
    assert s["integrity"]["planned_map_runs"] == 3
    assert s["integrity"]["collected_map_runs"] == s["integrity"]["scored_map_runs"] == 2
    assert s["integrity"]["missing_event_files"] == 1
    assert s["integrity"]["missing_run_end_runs"] == 1
    assert not s["integrity"]["complete"]
    assert s["usage"]["cost_usd_total"] is None
    assert s["usage"]["reported_cost_usd"] == pytest.approx(0.04)
    assert all(p is None for p in s["progress"]["curve"]["mean"])
    assert not s["call_progress"]["complete"]


def test_usage_missing_is_unknown_with_explicit_coverage(tmp_path):
    s = summarize_evaluations([_run(tmp_path / "run", usage=False)])
    assert s["usage"]["input_tokens_total"] is None
    assert s["usage"]["cost_usd_total"] is None
    assert s["usage"]["input_usage"]["reported_fraction"] == 0
    assert s["usage"]["cost_usage"]["missing_calls"] == 2
    assert s["call_progress"]["complete"]  # Missing tokens do not erase known call counts.


def test_friction_reads_current_feedback_and_separates_failed_transport(tmp_path):
    records = [
        {"type": "agent_action", "agent_step": 1},
        {"type": "action_result", "agent_step": 1, "action": {"actions": [{}, {}, {}]},
         "result": [{"ok": True}, {"ok": False}],
         "action_feedback": {"last_actions": [
             {"execution": {"status": "completed"}}, {"execution": {"status": "error"}},
             {"execution": {"status": "skipped"}}]}},
        {"type": "model_error", "agent_step": 2, "response_complete": False},
        {"type": "agent_action", "agent_step": 2, "parse_error": "timeout"},
        {"type": "model_response", "agent_step": 3},
        {"type": "agent_action", "agent_step": 3, "parse_error": "invalid_json"},
    ]
    (tmp_path / "decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    s = summarize_friction([load_run_log(tmp_path)])
    assert s["decisions"] == 3 and s["envelope_decisions"] == 2
    assert s["envelope_parse_failures"] == s["transport_failed_decisions"] == 1
    assert s["envelope_validity_rate"] == 0.5
    assert s["completed_rate"] == s["error_rate"] == 0.5
    assert s["actions_skipped"] == 1
    assert s["wasted_decisions"] == 2


def test_infrastructure_is_visible_and_never_a_normal_plateau(tmp_path):
    s = summarize_evaluations([_run(tmp_path / "run", status="environment_error")])
    assert s["integrity"]["infrastructure_error_runs"] == 1
    assert s["budget"]["termination_counts"] == {"infrastructure_error": 1}
    assert s["progress"]["final_progress"] == pytest.approx(1 / 3)
    assert s["progress"]["progress@300s"] is None


def test_incomplete_plot_uses_the_audited_curve(tmp_path, monkeypatch):
    import pbench.eval.evaluate_multiple as evaluator
    captured = []
    def plot(curve, **kwargs):
        captured.append(curve)
        return "plot.png"
    monkeypatch.setattr(evaluator, "plot_progress_curve", plot)
    s = summarize_evaluations([_run(tmp_path / "run")], expected_map_runs=2, plot_progress=True)
    assert s["progress"]["curve_plot"] == "plot.png"
    assert captured and not captured[0]["complete"]
    assert all(value is None for value in captured[0]["mean"])
