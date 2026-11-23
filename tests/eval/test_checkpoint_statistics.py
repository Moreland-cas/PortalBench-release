"""Checkpoint prefix credit must agree across progress, effort and penalties."""

from copy import deepcopy

import pytest

from pbench.eval.aggregates.effort import summarize_effort
from pbench.eval.evaluate_one import evaluate_memory_run


def snapshot(path):
    return {"version": "velocity_trapezoid_v2", "path_integral": path,
            "yaw_integral": 2, "pitch_integral": 1,
            "sample_count": 2, "valid_sample_count": 2,
            "missing_interval_seconds": 0}


def progress(rank, time, path=42, **extra):
    return {"event_type": "progress", "progress_id": str(rank),
            "life_time": time, "effort": snapshot(path), **extra}


def portal(time):
    return {"event_type": "event", "device": "portal",
            "trigger_function": "OnPlacedSuccessfully", "life_time": time}


def evaluate(lives):
    payload = {"schema_version": 4,
               "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 100},
               "lives": [{"life_id": i, **life} for i, life in enumerate(lives)]}
    before = deepcopy(payload)
    result = evaluate_memory_run(
        session_payload=payload,
        map_spec={"map_id": "m", "progress": [
            {"index": i, "id": f"checkpoint-{i}"} for i in (1, 2, 3)]},
        metrics=("progress", "effort", "penalty"),
    )
    assert payload == before
    return result


def test_sparse_final_checkpoint_matches_runtime_prefix_events():
    sparse = evaluate([{"events": [portal(1), progress("checkpoint-3", 10)]}])
    full = evaluate([{"events": [portal(1), *(progress(i, 10) for i in (1, 2, 3))]}])
    for family in ("progress", "effort", "penalty"):
        assert sparse.records[family]["metrics"] == full.records[family]["metrics"]
    effort = sparse.records["effort"]
    assert effort["metrics"]["path_to_progress"] == {"1": 42, "2": 42, "3": 42}
    assert effort["metrics"]["run_path_to_progress"] == {"1": 42, "2": 42, "3": 42}
    assert [row["t"] for row in effort["series"]["first_progress_events"]] == [10] * 3
    aggregate = summarize_effort([sparse])["path_to_progress"]
    assert [aggregate[str(i)]["reached_count"] for i in (1, 2, 3)] == [1] * 3


def test_jump_preserves_earlier_arrivals_and_ignores_later_replays():
    result = evaluate([{"events": [
        progress(1, 2, 5), portal(3), progress(3, 10, 42),
        portal(11), progress(2, 12, 80), progress(3, 13, 90),
    ]}])
    assert result.records["effort"]["metrics"]["path_to_progress"] == {
        "1": 5, "2": 42, "3": 42}
    assert [row["t"] for row in result.records["effort"]["series"]["first_progress_events"]] == [2, 10, 10]
    penalties = result.records["penalty"]["metrics"]
    assert [penalties[f"portal_spawned@p{i}"] for i in (1, 2, 3)] == [0, 1, 1]


def test_credit_uses_source_life_effort_and_cumulative_offsets():
    result = evaluate([
        {"events": [progress(1, 1, 5), portal(2)],
         "time_end": 4, "effort_end": snapshot(10)},
        {"events": [portal(1), progress(3, 2, 7)]},
    ])
    metrics = result.records["effort"]["metrics"]
    assert metrics["path_to_progress"] == {"1": 5, "2": 7, "3": 7}
    assert metrics["run_path_to_progress"] == {"1": 5, "2": 17, "3": 17}
    assert [row["t"] for row in result.records["effort"]["series"]["first_progress_events"]] == [1, 6, 6]
    assert result.records["penalty"]["metrics"]["portal_spawned@p2"] == 2


@pytest.mark.parametrize("time", [None, 10])
def test_unknown_and_post_terminal_events_do_not_credit_ranks(time):
    result = evaluate([{"events": [
        progress("unknown", 1), portal(2), progress(2, time),
        progress(3, 12, post_terminal=True),
    ]}])
    assert result.records["progress"]["metrics"]["max_prefix"] == 2
    assert result.records["effort"]["metrics"]["path_to_progress"] == {"1": 42, "2": 42}
    assert "portal_spawned@p3" not in result.records["penalty"]["metrics"]
    assert result.records["effort"]["diagnostics"]["effort_unknown_progress_id_count"] == 1
    assert result.records["penalty"]["diagnostics"]["penalty_unknown_progress_id_count"] == 1


def test_missing_effort_remains_unknown_for_credited_nodes():
    result = evaluate([{"events": [progress(3, 10, effort={})]}])
    metrics = result.records["effort"]["metrics"]
    assert "path_to_progress" not in metrics
    rows = result.records["effort"]["series"]["first_progress_events"]
    assert [row["rank"] for row in rows] == [1, 2, 3]
    assert all(row["path"] is None for row in rows)


def test_skip_middle_then_exit_credits_full_score_and_warns(caplog):
    # Five milestones: reach 1, skip to 3, then exit without emitting 4 or 5.
    payload = {
        "schema_version": 4,
        "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 100},
        "lives": [{"life_id": 0, "events": [
            progress(1, 2, 5), portal(3), progress(3, 10, 20),
            {"event_type": "event", "device": "door", "trigger_entity": "exit-door",
             "trigger_function": "OnPlayerPass", "life_time": 15, "effort": snapshot(30)},
        ]}],
    }
    spec = {"map_id": "m", "entities": [
        {"name": "exit_door", "targetname": "exit-door", "classname": "prop_testchamber_door"}],
        "progress": [{"index": i} for i in range(1, 6)]}
    before = deepcopy(payload)
    result = evaluate_memory_run(session_payload=payload, map_spec=spec)
    assert payload == before
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["metrics"]["max_normalized"] == 1
    assert [(p["t"], p["prefix"]) for p in result.records["progress"]["series"]["time_curve"]] == [
        (2, 1), (10, 3), (15, 5)]
    assert result.records["effort"]["metrics"]["path_to_progress"] == {
        "1": 5, "2": 20, "3": 20, "4": 30, "5": 30}
    assert result.records["penalty"]["metrics"]["portal_spawned@p5"] == 1
    warnings = result.records["run"]["diagnostics"]["completion_warnings"]
    assert [w["code"] for w in warnings] == [
        "progress_checkpoint_skipped", "exit_door_progress_mismatch"]
    assert warnings[0]["skipped_progress_ids"] == ["2"]
    assert warnings[1]["missing_progress_ids"] == ["4", "5"]
    assert "progress_checkpoint_skipped" in caplog.text


@pytest.mark.parametrize("skipped", [["1", "2"], ["1", "2", "3"]])
def test_runtime_backfill_keeps_skip_warning_provenance(skipped):
    result = evaluate([{"events": [progress(1, 10), progress(2, 10),
        progress(3, 10, skipped_progress_ids=skipped)]}])
    warning, = result.records["run"]["diagnostics"]["completion_warnings"]
    assert warning["skipped_progress_ids"] == skipped
    assert result.records["progress"]["metrics"]["max_normalized"] == 1


def test_sequential_progress_has_no_skip_warning():
    result = evaluate([{"events": [progress(1, 2), progress(2, 5), progress(3, 10)]}])
    assert "diagnostics" not in result.records["run"]


def test_exit_uses_same_state_effort_without_losing_earlier_credit(normalized_map_spec):
    payload = {
        "schema_version": 4,
        "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 100},
        "lives": [{"life_id": 0, "events": [
            progress("entered", 2, 5),
            {"event_type": "event", "device": "door", "trigger_entity": "exit-door",
             "trigger_function": "OnPlayerPass", "life_time": 10},
            progress("solved", 10, 30),
        ]}],
    }
    result = evaluate_memory_run(session_payload=payload, map_spec=normalized_map_spec)
    assert result.records["progress"]["metrics"]["max_normalized"] == 1
    assert result.records["effort"]["metrics"]["path_to_progress"] == {"1": 5, "2": 30}
    assert "diagnostics" not in result.records["run"]


@pytest.mark.parametrize("delay, expected_path", [(0, 30), (0.00005, 30), (0.016, None)])
def test_exit_effort_time_tolerance_does_not_grow_with_run_duration(
    normalized_map_spec, delay, expected_path,
):
    payload = {
        "schema_version": 4,
        "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 1800},
        "lives": [{"life_id": 0, "events": [
            progress("entered", 2, 5),
            {"event_type": "event", "device": "door", "trigger_entity": "exit-door",
             "trigger_function": "OnPlayerPass", "life_time": 1700},
            progress("solved", 1700 + delay, 30),
        ]}],
    }
    result = evaluate_memory_run(session_payload=payload, map_spec=normalized_map_spec)
    effort = result.records["effort"]
    assert effort["metrics"]["path_to_progress"]["1"] == 5
    final = effort["series"]["first_progress_events"][-1]
    assert final["t"] == 1700
    assert final["path"] == expected_path
    if expected_path is None:
        assert "2" not in effort["metrics"]["path_to_progress"]
        assert "2" not in effort["metrics"]["run_path_to_progress"]
