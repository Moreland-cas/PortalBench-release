"""Offline task success uses the same completion deadline as execution."""
import pytest

from pbench.env.benchmark.record import BenchmarkRecord
from pbench.eval.evaluate_one import evaluate_memory_run


@pytest.mark.parametrize("game_time, agent_time, count_agent_time, success", [
    (4.0, 0.0, False, True),
    (5.0, 0.0, False, True),
    (6.0, 0.0, False, False),
    (4.0, 2.0, False, True),
    (4.0, 1.0, True, True),
    (4.0, 2.0, True, False),
])
def test_success_requires_completion_within_budget(game_time, agent_time,
                                                 count_agent_time, success):
    record = BenchmarkRecord(
        map_id="m", time_limit_seconds=5.0, count_agent_time=count_agent_time,
        map_spec={"map_id": "m", "progress": [{"id": "done"}]})
    record.apply_event({"event_type": "progress", "progress_id": "done",
                        "life_time": game_time, "agent_time_before_event": agent_time})
    result = evaluate_memory_run(session_payload=record.to_dict(), map_spec=record.map_spec, metrics=("task",))
    metrics = result.records["task"]["metrics"]
    assert metrics["success"] is success
    assert metrics["tts_success_only"] == (game_time if success else None)
    assert metrics["tts_capped"] == (game_time if success else 5.0)


def test_legacy_session_defaults_to_gameplay_budget_across_lives():
    record = BenchmarkRecord(
        map_id="m", time_limit_seconds=5.0,
        map_spec={"map_id": "m", "progress": [{"id": "done"}]})
    record.apply_event({"event_type": "player_death", "life_time": 3.0})
    record.apply_event({"event_type": "progress", "progress_id": "done", "life_time": 3.0})
    payload = record.to_dict()
    del payload["run"]["count_agent_time"]
    result = evaluate_memory_run(session_payload=payload, map_spec=record.map_spec, metrics=("task",))
    assert result.records["task"]["metrics"]["success"] is False
