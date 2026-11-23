"""Whole-run effort includes failed lives and the tail after the last milestone."""
import json
from types import SimpleNamespace

import pytest

from pbench.env.benchmark.record import BenchmarkRecord
from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.eval.evaluate_one import evaluate_memory_run
from pbench.eval.aggregates.effort import summarize_effort


def _snapshot(path, view=2):
    return {"version": "velocity_trapezoid_v2", "path_integral": path,
            "yaw_integral": view, "pitch_integral": 0,
            "sample_count": 2, "valid_sample_count": 2, "missing_interval_seconds": 0}


def _record():
    record = BenchmarkRecord(map_id="m", map_spec={"map_id": "m", "progress": [{"index": 1}, {"index": 2}]})
    record.start_life(0)
    record.apply_event({"event_type": "progress", "progress_id": "1", "life_time": 1,
                        "effort": _snapshot(5)})
    record.apply_event({"event_type": "player_death", "life_time": 2, "effort": _snapshot(10, 3)})
    record.start_life(0)
    record.apply_event({"event_type": "progress", "progress_id": "2", "life_time": 1,
                        "effort": _snapshot(7, 4)})
    return record


def _evaluate(record):
    return evaluate_memory_run(session_payload=record.to_dict(), map_spec=record.map_spec, metrics=("effort",))


def test_life_end_totals_include_death_and_post_milestone_tail():
    record = _record()
    record.end_current_life(4, append_next=False, effort_end=_snapshot(20, 5))
    run = _evaluate(record)
    m = run.records["effort"]["metrics"]
    assert m["path_total"] == 30 and m["view_total"] == 8
    assert m["path_to_progress"]["2"] == 7
    assert m["run_path_to_progress"]["2"] == 17
    assert m["run_view_to_progress"]["2"] == 7
    assert summarize_effort([run])["totals"]["path"]["total"] == 30
    assert record.lives[0].effort_end["path_integral"] == 10


def test_missing_endpoint_is_unknown_not_last_progress_value():
    record = _record()
    record.end_current_life(4, append_next=False)
    run = _evaluate(record)
    assert run.records["effort"]["metrics"]["path_total"] is None
    assert run.records["effort"]["metrics"]["reported_path_total"] == 10
    assert run.records["effort"]["diagnostics"]["effort_missing_end_lives"] == [1]
    assert summarize_effort([run])["totals"]["path"]["missing_runs"] == 1
    assert summarize_effort([run])["totals"]["path"]["reported_total"] == 10


def test_missing_prior_life_does_not_invent_run_to_progress_value():
    record = _record()
    record.lives[0].effort_end = None
    record.end_current_life(4, append_next=False, effort_end=_snapshot(20))
    m = _evaluate(record).records["effort"]["metrics"]
    assert m["path_total"] is None
    assert "2" not in m["run_path_to_progress"]
    assert m["path_to_progress"]["2"] == 7


def test_sampling_gap_invalidates_whole_run_total():
    record = _record()
    snapshot = _snapshot(20)
    snapshot["missing_interval_seconds"] = 0.2
    record.end_current_life(4, append_next=False, effort_end=snapshot)
    assert _evaluate(record).records["effort"]["metrics"]["path_total"] is None


@pytest.mark.parametrize("value", [None, "2", True, -1, float("nan")])
def test_malformed_sampling_counter_is_unknown(value):
    record = _record()
    snapshot = _snapshot(20)
    snapshot["valid_sample_count"] = value
    record.end_current_life(4, append_next=False, effort_end=snapshot)
    assert _evaluate(record).records["effort"]["metrics"]["path_total"] is None


def test_milestone_sampling_gap_does_not_invent_run_to_progress_value():
    record = _record()
    record.lives[1].events[0]["effort"]["missing_interval_seconds"] = 0.1
    record.end_current_life(4, append_next=False, effort_end=_snapshot(20))
    metrics = _evaluate(record).records["effort"]["metrics"]
    assert "2" not in metrics["run_path_to_progress"]
    assert metrics["path_to_progress"]["2"] == 7


def test_finalize_queries_snapshot_and_environment_persists_it(tmp_path):
    record = _record()
    class Console:
        def command(self, command, **kwargs):
            assert "SessionTimeJson" in command
            return json.dumps({"life_time": 4, "life_started": True, "effort": _snapshot(20)})
    env = PortalBenchEnv(SimpleNamespace(console=Console()), None, None)
    env.record = record
    env.lifecycle = BenchmarkLifecycle(record)
    output = tmp_path / "events.json"
    env.finish(6, output)
    assert json.loads(output.read_text())["lives"][1]["effort_end"]["path_integral"] == 20
    assert _evaluate(record).records["effort"]["metrics"]["path_total"] == 30


def test_event_call_attribution_and_zero_based_life_annotation():
    record = _record()
    env = PortalBenchEnv(SimpleNamespace(), None, None)
    env.record = record
    env.lifecycle = BenchmarkLifecycle(record)
    env.configure_time_sources(wall_elapsed=lambda: 2, agent_time=lambda: 0,
                               environment_overhead=lambda _: None, model_calls=lambda: 9)
    event = {"event_type": "progress", "life_time": 1}
    env._annotate_event(event)
    assert event["completed_model_calls"] == 9
    record.annotate_event(1, 0, {"new_annotation": True})
    assert record.lives[1].events[0]["new_annotation"]
    assert "new_annotation" not in record.lives[0].events[0]
