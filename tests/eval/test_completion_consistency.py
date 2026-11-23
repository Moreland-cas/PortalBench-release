"""Exit/progress mismatches warn; invalid terminal transport still fails."""

from copy import deepcopy

import pytest

from pbench.env.benchmark.record import BenchmarkRecord
from pbench.eval.completion import TerminalSettlementError
from pbench.eval.evaluate_multiple import evaluate_multiple_runs
from pbench.eval.evaluate_one import evaluate_memory_run, evaluate_run


def exit_pass(**overrides):
    return {"event_type": "event", "device": "door", "trigger_entity": "exit-door",
            "trigger_function": "OnPlayerPass", "life_time": 9.0, **overrides}


def progress(progress_id, time=9.1):
    return {"event_type": "progress", "progress_id": progress_id, "life_time": time}


def record(spec, events):
    result = BenchmarkRecord(map_id=spec["map_id"], map_spec=spec, time_limit_seconds=10)
    result.apply_events(events)
    return result


@pytest.mark.parametrize("metrics", [None, ("progress",), ("task",), ()])
@pytest.mark.parametrize("events", [
    [exit_pass()],
    [progress("entered"), exit_pass()],
])
def test_exit_without_complete_prefix_warns_for_any_metric_selection(normalized_map_spec, metrics, events, caplog):
    session = record(normalized_map_spec, events)
    result = evaluate_memory_run(session_payload=session.to_dict(), metrics=metrics)
    warning, = result.records["run"]["diagnostics"]["completion_warnings"]
    assert warning["code"] == "exit_door_progress_mismatch"
    assert warning["level"] == "warning"
    message = warning["message"]
    assert message in caplog.text
    assert session.run_id in message and session.map_id in message
    assert "life_id=0" in message and "exit_game_time=9.0" in message
    assert "missing_progress_ids=" in message


def test_progress_from_previous_life_does_not_hide_exit_mismatch(normalized_map_spec):
    session = record(normalized_map_spec, [progress("entered"), progress("solved"),
                                          {"event_type": "player_death", "life_time": 9.5},
                                          exit_pass()])
    result = evaluate_memory_run(session_payload=session.to_dict())
    warning, = result.records["run"]["diagnostics"]["completion_warnings"]
    assert warning["life_id"] == 1 and warning["progress_prefix"] == 0


def test_final_checkpoint_credits_missing_prefix_at_exit(normalized_map_spec):
    session = record(normalized_map_spec, [exit_pass(), progress("solved")])
    result = evaluate_memory_run(session_payload=session.to_dict())
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["metrics"]["max_normalized"] == 1


@pytest.mark.parametrize("output", ["OnPlayerPass", "OnPlayerPassed"])
def test_same_batch_progress_after_exit_is_valid_and_uses_exit_time(normalized_map_spec, output):
    session = record(normalized_map_spec, [progress("entered", 2),
                                          exit_pass(trigger_function=output), progress("solved")])
    before = deepcopy(session.to_dict())
    result = evaluate_memory_run(session_payload=before)
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["task"]["metrics"]["tts_success_only"] == 9
    assert result.records["progress"]["metrics"]["max_normalized"] == 1
    assert before == session.to_dict()


@pytest.mark.parametrize("events, expected", [
    ([progress("entered", 2), progress("solved", 5)], True),
    ([exit_pass(trigger_entity="entrance-door")], False),
    ([exit_pass(trigger_function="OnFullyOpen")], False),
    ([], False),
])
def test_progress_only_timeout_and_other_door_events_keep_existing_scoring(normalized_map_spec, events, expected):
    result = evaluate_memory_run(session_payload=record(normalized_map_spec, events).to_dict())
    assert result.records["task"]["metrics"]["success"] is expected


@pytest.mark.parametrize("count_agent_time, exit_time, expected", [
    (False, 10.0, True), (False, 10.1, False), (True, 9.0, False),
])
def test_exit_success_uses_same_budget_policy(normalized_map_spec, count_agent_time, exit_time, expected):
    session = record(normalized_map_spec, [progress("entered", 1),
                                          exit_pass(life_time=exit_time, agent_time_before_event=2),
                                          progress("solved", 10.2)])
    session.count_agent_time = count_agent_time
    result = evaluate_memory_run(session_payload=session.to_dict())
    assert result.records["task"]["metrics"]["success"] is expected


def test_disk_and_multi_run_evaluation_continue_with_warning(tmp_path, normalized_map_spec):
    run_dir = tmp_path / "bad-map"
    session = record(normalized_map_spec, [exit_pass()])
    session.save_json(run_dir / "events.json")
    result = evaluate_run(run_dir / "events.json")
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["metrics"]["max_prefix"] == 2
    assert result.records["run"]["diagnostics"]["completion_warnings"]
    other = tmp_path / "good-map"
    record(normalized_map_spec, [progress("solved", 5)]).save_json(other / "events.json")
    batch = evaluate_multiple_runs([run_dir, other])
    assert len(batch["runs"]) == 2
    assert batch["summary"]["progress"]["n"] == 2


def terminal(spec, ids):
    return {"event_type": "task_terminal", "protocol": 1, "map_id": spec["map_id"],
            "reason": "exit_door", "life_time": 9, "progress_total": 2,
            "progress_ids": ids, "settlement_error": None}


def test_exit_credits_full_prefix_without_using_post_terminal_simulation(normalized_map_spec):
    session = record(normalized_map_spec, [progress("entered", 1), exit_pass(),
                                          terminal(normalized_map_spec, ["entered"]),
                                          progress("solved", 11)])
    session.termination_protocol = 1
    result = evaluate_memory_run(session_payload=session.to_dict())
    warning, = result.records["run"]["diagnostics"]["completion_warnings"]
    assert warning["progress_prefix"] == 1
    assert result.records["progress"]["metrics"]["max_normalized"] == 1.0
    assert result.records["progress"]["series"]["time_curve"][-1]["t"] == 9


def test_same_state_terminal_settlement_preserves_success_and_time(normalized_map_spec):
    session = record(normalized_map_spec, [progress("entered", 1), exit_pass(),
                                          progress("solved", 9),
                                          terminal(normalized_map_spec, ["entered", "solved"]),
                                          progress("solved", 11)])
    session.termination_protocol = 1
    result = evaluate_memory_run(session_payload=session.to_dict())
    assert result.records["task"]["metrics"]["tts_success_only"] == 9
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["series"]["time_curve"][-1]["t"] == 9


@pytest.mark.parametrize("fault", ["missing", "error", "wrong_ids", "wrong_map", "wrong_time"])
def test_new_protocol_cannot_score_missing_or_inconsistent_terminal_snapshot(normalized_map_spec, fault):
    events = [progress("entered", 1), exit_pass(), progress("solved", 9)]
    snapshot = terminal(normalized_map_spec, ["entered", "solved"])
    if fault == "error":
        snapshot["settlement_error"] = "predicate failed"
    elif fault == "wrong_ids":
        snapshot["progress_ids"] = ["entered"]
    elif fault == "wrong_map":
        snapshot["map_id"] = "different-map"
    elif fault == "wrong_time":
        snapshot["life_time"] = 12
    if fault != "missing":
        events.append(snapshot)
    session = record(normalized_map_spec, events)
    session.termination_protocol = 1
    with pytest.raises(TerminalSettlementError, match="terminal_settlement_failed"):
        evaluate_memory_run(session_payload=session.to_dict())
