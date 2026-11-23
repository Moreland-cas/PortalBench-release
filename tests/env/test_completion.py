"""Exit-door outputs stop gameplay independently of milestone sampling."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pbench.control import ControlResult
from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.observation import ObservationConfig
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.experiments.runner import AgentDecision, ExpRunner
from tests.support.experiment import Clock, Runtime, make_config


def exit_pass(**overrides):
    return {
        "event_type": "event", "device": "door",
        "trigger_entity": "exit-door", "trigger_function": "OnPlayerPass",
        "life_time": 10.0, **overrides,
    }


def make_environment(map_spec):
    pending, calls = [], []

    def poll():
        events = pending[:]
        pending.clear()
        return events

    console = SimpleNamespace(poll_raw_text=lambda: "", poll_events=poll,
                              command=lambda text: calls.append(text))
    runtime = SimpleNamespace(console=console, resume=lambda: calls.append("resume"),
                              setpause=lambda: calls.append("pause"))
    executor = SimpleNamespace(release_inputs=lambda: calls.append("release"))
    env = PortalBenchEnv(runtime, PortalBenchEnvConfig(Path("unused")), executor)
    env.record = BenchmarkRecord(map_id="workshop/test_map", map_spec=map_spec)
    env.lifecycle = SimpleNamespace(restore_after_player_death=lambda *a, **kw: calls.append("reload"))
    env.configure_time_sources(wall_elapsed=lambda: 500.0, agent_time=lambda: 20.0,
                               environment_overhead=lambda value: None)
    return env, pending, calls


@pytest.mark.parametrize("output", ["OnPlayerPass", "OnPlayerPassed"])
def test_exit_pass_stops_active_action_and_rejects_further_actions(normalized_map_spec, output):
    env, pending, calls = make_environment(normalized_map_spec)

    def execute(action, *, should_abort, **kwargs):
        pending.append(exit_pass(trigger_function=output))
        assert should_abort() == "task completed"
        return ControlResult(False, "task completed")

    env.action_executor.execute = execute
    env.step(Action("wait", {"seconds": 30}))
    assert env.completed and env.completion_reason == "exit_door"
    assert env.completion_budget_seconds(count_agent_time=False) == 10.0
    assert env.completion_budget_seconds(count_agent_time=True) == 30.0
    assert calls == ["resume", "pause", "release"]
    assert not any(e["event_type"] == "progress" for e in env.record.current_life.events)
    assert env.step(Action("wait", {"seconds": 1})).rejected
    assert calls == ["resume", "pause", "release"]


@pytest.mark.parametrize("overrides", [
    {"trigger_entity": "entrance-door"},
    {"trigger_entity": "pre_entrance_door"},
    {"trigger_entity": "another-exit-door"},
    {"trigger_function": "OnFullyOpen"},
    {"trigger_function": "OnFullyClosed"},
    {"event_type": "trigger"},
])
def test_only_raw_exit_pass_is_a_completion_signal(normalized_map_spec, overrides):
    record = BenchmarkRecord(map_id="test", map_spec=normalized_map_spec)
    assert not record.is_stop_event(exit_pass(**overrides))


@pytest.mark.parametrize("index, expected", [(None, False), (41, False), (42, True)])
def test_exit_matches_frozen_entity_index(normalized_map_spec, index, expected):
    spec = deepcopy(normalized_map_spec)
    next(e for e in spec["entities"] if e["name"] == "exit_door")["entity_index"] = 42
    record = BenchmarkRecord(map_id="test", map_spec=spec)
    assert record.is_stop_event(exit_pass(trigger_entity_index=index)) is expected


def test_unconfigured_exit_name_does_not_complete_map(normalized_map_spec):
    spec = deepcopy(normalized_map_spec)
    spec["entities"] = [e for e in spec["entities"] if e["name"] != "exit_door"]
    assert not BenchmarkRecord(map_id="test", map_spec=spec).is_stop_event(exit_pass())


@pytest.mark.parametrize("signal", [exit_pass(), {
    "event_type": "progress", "progress_id": "solved", "life_time": 10.0,
}])
def test_ready_barrier_and_later_events_preserve_first_completion_time(normalized_map_spec, signal):
    env, pending, _ = make_environment(normalized_map_spec)
    env.record.apply_event(signal)
    env._sync_completion_from_record()
    first_reason = env.completion_reason
    pending.extend([exit_pass(life_time=12), {
        "event_type": "progress", "progress_id": "solved", "life_time": 15,
    }])
    env._collect_events()
    assert env.completed
    assert env.completion_reason == first_reason
    assert env.completion_budget_seconds(count_agent_time=False) == 10


def test_exit_detected_after_action_pauses_without_restoring_death(normalized_map_spec):
    env, pending, calls = make_environment(normalized_map_spec)
    env.record.end_current_life(7.0)

    def execute(*args, **kwargs):
        pending.extend([exit_pass(), {"event_type": "player_death", "life_time": 11}])
        return ControlResult(True, "waited")

    env.action_executor.execute = execute
    env.step(Action("wait", {"seconds": 30}))
    assert env.completed
    assert "reload" not in calls
    assert env.completion_budget_seconds(count_agent_time=False) == 17
    assert "pause" in calls and "release" in calls


def test_terminal_barrier_drains_progress_without_advancing_game_and_freezes_statistics(
    normalized_map_spec, tmp_path,
):
    env, pending, calls = make_environment(normalized_map_spec)
    env.record.termination_protocol = 1
    pending.extend([{"event_type": "progress", "progress_id": "entered", "life_time": 1},
                    exit_pass()])
    env._collect_events()
    effort = {"path_integral": 12.0, "yaw_integral": 3.0}

    def command(text, *, timeout):
        assert text == "script printl(PBench.Completion.SnapshotJson())" and timeout == 2
        pending.extend([{"event_type": "progress", "progress_id": "solved", "life_time": 10},
                        {"event_type": "task_terminal", "protocol": 1,
                         "map_id": env.record.map_id, "reason": "exit_door", "life_time": 10,
                         "progress_ids": ["entered", "solved"], "progress_total": 2,
                         "effort": effort, "settlement_error": None},
                        {"event_type": "player_death", "life_time": 12}])

    env.runtime.console.command = command
    env.settle_completion()
    assert env._terminal_confirmed and not calls
    assert env.record.current_life_id == 0
    assert env.record.current_life.events[-1]["post_terminal"]
    assert env.game_time_seconds() == 10
    env.finish(12, tmp_path / "events.json")
    assert env.record.current_life.time_end == 10
    assert env.record.current_life.effort_end == effort
    assert env.completion_budget_seconds(count_agent_time=True) == 30


def test_incomplete_exit_progress_does_not_block_settlement_or_evaluation(
    normalized_map_spec, tmp_path,
):
    from pbench.eval.evaluate_one import evaluate_run

    env, pending, _ = make_environment(normalized_map_spec)
    env.record.termination_protocol = 1
    pending.extend([{"event_type": "progress", "progress_id": "entered", "life_time": 1},
                    exit_pass()])
    env._collect_events()

    def command(text, **kwargs):
        pending.append({"event_type": "task_terminal", "protocol": 1,
                        "map_id": env.record.map_id, "reason": "exit_door", "life_time": 10,
                        "progress_ids": ["entered"], "progress_total": 2,
                        "effort": {}, "settlement_error": None})

    env.runtime.console.command = command
    env.settle_completion()
    assert env._terminal_confirmed and env.record.termination_error is None
    assert env.completed and env.completion_reason == "exit_door"
    path = tmp_path / "events.json"
    env.finish(12, path)
    result = evaluate_run(path)
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["metrics"]["max_normalized"] == 1.0
    assert result.records["run"]["diagnostics"]["completion_warnings"]


@pytest.mark.parametrize("fault", ["missing", "timeout", "wrong_map", "sampler_error"])
def test_terminal_barrier_failure_is_explicit_and_persistable(normalized_map_spec, fault):
    env, pending, _ = make_environment(normalized_map_spec)
    env.record.termination_protocol = 1
    pending.append(exit_pass())
    env._collect_events()

    def command(text, **kwargs):
        if fault == "timeout":
            raise TimeoutError("no acknowledgement")
        if fault != "missing":
            pending.append({"event_type": "task_terminal", "protocol": 1,
                            "map_id": "wrong" if fault == "wrong_map" else env.record.map_id,
                            "reason": "exit_door", "life_time": 10,
                            "settlement_error": "predicate error" if fault == "sampler_error" else None})

    env.runtime.console.command = command
    with pytest.raises(RuntimeError, match="terminal_settlement_failed"):
        env.settle_completion()
    assert not env._terminal_confirmed
    assert "terminal_settlement_failed" in env.record.to_dict()["run"]["termination_error"]


@pytest.mark.parametrize("prior_life_seconds", [0.0, 7.0])
def test_missing_terminal_event_recovers_from_cache_without_advancing_game(
    normalized_map_spec, tmp_path, prior_life_seconds,
):
    env, pending, calls = make_environment(normalized_map_spec)
    env.record.termination_protocol = 1
    if prior_life_seconds:
        env.record.end_current_life(prior_life_seconds)
    pending.append(exit_pass())
    env._collect_events()
    effort = {"path_integral": 12.0, "yaw_integral": 3.0}
    cached = {"event_type": "task_terminal", "protocol": 1,
              "map_id": env.record.map_id, "reason": "exit_door", "life_time": 10,
              "progress_ids": ["entered", "solved"], "progress_total": 2,
              "effort": effort, "settlement_error": None}

    def command(text, *, timeout):
        assert text == "script printl(PBench.Completion.SnapshotJson())" and timeout == 2
        pending.append({"event_type": "progress", "progress_id": "solved", "life_time": 10})
        return json.dumps(cached)

    env.runtime.console.command = command
    env.settle_completion()
    terminal = env.record.terminal_event
    assert env._terminal_confirmed and not calls
    assert terminal["recovered_from"] == "completion_snapshot"
    assert terminal["game_time"] == prior_life_seconds + 10
    assert env.game_time_seconds() == prior_life_seconds + 10
    # Readback preserves the original event stream; it does not manufacture
    # the earlier progress claimed by the terminal snapshot.
    assert [e["progress_id"] for e in env.record.current_life.events
            if e["event_type"] == "progress"] == ["solved"]
    # A delayed original frame and a subsequent death stay diagnostic after
    # recovery; they cannot replace the snapshot or start another life.
    pending.extend([{**cached, "life_time": 12},
                    {"event_type": "player_death", "life_time": 12}])
    env._collect_events()
    assert env.record.terminal_event is terminal
    assert env.record.current_life.events[-1]["post_terminal"]
    assert env.record.current_life_id == (1 if prior_life_seconds else 0)
    env.finish(100, tmp_path / "events.json")
    assert env.record.current_life.time_end == 10
    assert env.record.current_life.effort_end == effort
    assert sum(e["event_type"] == "task_terminal" and not e.get("post_terminal")
               for e in env.record.current_life.events) == 1


@pytest.mark.parametrize("fault", [
    "null", "malformed", "not_object", "event_type", "protocol", "map_id", "reason",
    "life_time", "missing_time", "settlement_error",
])
def test_invalid_cached_terminal_is_rejected_without_recording_it(normalized_map_spec, fault):
    env, pending, _ = make_environment(normalized_map_spec)
    env.record.termination_protocol = 1
    pending.append(exit_pass())
    env._collect_events()
    cached = {"event_type": "task_terminal", "protocol": 1,
              "map_id": env.record.map_id, "reason": "exit_door", "life_time": 10,
              "settlement_error": None}
    if fault in {"event_type", "map_id", "reason"}:
        cached[fault] = "wrong"
    elif fault == "protocol":
        cached["protocol"] = 2
    elif fault == "life_time":
        cached["life_time"] = 11
    elif fault == "missing_time":
        del cached["life_time"]
    elif fault == "settlement_error":
        cached["settlement_error"] = "predicate error"
    reply = {"null": "null", "malformed": "{", "not_object": "[]"}.get(
        fault, json.dumps(cached))
    env.runtime.console.command = lambda *args, **kwargs: reply
    with pytest.raises(RuntimeError, match="terminal_settlement_failed"):
        env.settle_completion()
    assert not env._terminal_confirmed
    assert env.record.terminal_event is None
    assert not any(e["event_type"] == "task_terminal" for e in env.record.current_life.events)


def test_deadline_check_drains_in_budget_terminal_signal_before_timeout(tmp_path):
    from tests.support.experiment import AgentEnvironment

    clock = Clock()

    class Environment(AgentEnvironment):
        def __init__(self, runtime, config, executor):
            super().__init__(runtime, config, executor, clock)
            self.pending = False

        def game_time_seconds(self, **kwargs):
            return 301.0 if self.pending and not self.completed else 299.9

        def check_termination(self):
            self.completed = True

        def completion_budget_seconds(self, **kwargs):
            return 299.9 if self.completed else None

    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, time_limit_seconds=300))
    runner = ExpRunner(Runtime(), config, agent=lambda obs: None,
                       monotonic=clock, agent_env_factory=Environment)
    try:
        runner.start()
        runner.environment.pending = True
        assert runner._mark_timeout_if_needed()
        assert runner.completed and not runner.timed_out
        assert runner.stop_reason == "completed"
    finally:
        runner.finish()


@pytest.mark.parametrize("exit_time, count_agent_time, expected_status", [
    (9.0, False, "completed"), (10.0, False, "completed"),
    (10.1, False, "time_limit"), (9.0, True, "time_limit"),
])
def test_runner_stops_action_batch_at_exit_and_respects_event_budget(
    tmp_path, normalized_map_spec, exit_time, count_agent_time, expected_status,
):
    clock, runtime, executed = Clock(), Runtime(), []
    runtime.resume = lambda: runtime.events.append(("game", "resume"))
    runtime.capture_rgb = lambda: np.zeros((4, 6, 3), dtype=np.uint8)
    pending = []
    runtime.console.poll_raw_text = lambda: ""

    def poll():
        result = pending[:]
        pending.clear()
        return result

    runtime.console.poll_events = poll

    class Environment(PortalBenchEnv):
        def __init__(self, runtime, config, executor):
            def execute(action, **kwargs):
                executed.append(action)
                pending.append(exit_pass(life_time=exit_time))
                return ControlResult(True, "moved")

            super().__init__(runtime, config, SimpleNamespace(execute=execute))

        def prepare(self, *, python_time_limit_seconds, run_id=None):
            self.record = BenchmarkRecord(map_id="workshop/test_map", map_spec=normalized_map_spec,
                                          time_limit_seconds=python_time_limit_seconds)
            self.lifecycle = SimpleNamespace()
            return self.record

    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, time_limit_seconds=10,
                                        count_agent_time=count_agent_time),
                     environment=replace(config.environment, observation=ObservationConfig(
                         perception=False, execution_feedback=False)))
    runner = ExpRunner(runtime, config, agent=lambda obs: None,
                       monotonic=clock, agent_env_factory=Environment)
    try:
        runner.start()
        # Simulate four seconds of deliberation, preserving the actual runner clock.
        runner.clock.agent_time_seconds = 4.0
        action = Action("wait", {"seconds": 1})
        runner.pending_decision = AgentDecision(ActionBatch((action, action)), 0, {},
                                               runner.current_observation.frame_ref)
        runner.phase = "action_ready"
        runner.execute_pending_action()
        assert len(executed) == 1
        assert runner.is_finished
        assert runner.stop_reason == expected_status
        assert len(runner.observation_boundary.pending_action_feedback()["last_actions"]) == 2
        summary = runner.finish()
        assert summary["completion_reason"] == "exit_door"
        assert summary["status"] == expected_status
        assert summary["completed"] is (expected_status == "completed")
    finally:
        runner.finish()
