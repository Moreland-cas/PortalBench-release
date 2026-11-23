"""Execution telemetry keeps real timestamps without leaking into game events."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pbench.env.benchmark.actions import Action
from pbench.env.benchmark.boundary import AgentObservationBoundary
from pbench.harnesses.pbench_baseline_harness.context import agent_message_payload
from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.observation import AgentObservation, ObservationConfig
from pbench.env.benchmark.pose_trace import ExecutionPoseTrace
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.control import ControlResult


POSE = {"position": [0, 0, 64], "forward": [1, 0, 0], "up": [0, 0, 1]}


def event(trace, phase, time, pose=POSE, life=0, index=None):
    return {"event_type": "execution_pose", "round_id": trace.round_id,
            "life_id": life, "action_index": trace.action_index if index is None else index,
            "phase": phase, "life_time": time, "camera_pose": pose}


def test_real_samples_preserve_gaps_stationary_intervals_and_teleport_jumps():
    trace = ExecutionPoseTrace(capture_pose=True)
    trace.begin_action(0, 0)
    trace.accept(event(trace, "start", 0.25))
    trace.accept(event(trace, "sample", 1.37))
    trace.accept(event(trace, "sample", 2.29, pose=None))
    moved = {**POSE, "position": [10000, 0, 64]}
    trace.accept(event(trace, "end", 3.41, pose=moved))
    trace.begin_action(0, 0)
    trace.accept(event(trace, "start", 3.41, pose=moved))
    trace.accept(event(trace, "end", 3.68, pose=moved))
    assert [s["game_time_seconds"] for s in trace.samples] == [0.25, 1.37, 3.41, 3.68]
    assert trace.samples[2]["camera_pose"]["position"][0] == 10000
    assert trace.timings[0] == {"life_id": 0, "start_game_time_seconds": 0.25,
                                "end_game_time_seconds": 3.41}
    assert trace.timings[1] == {"life_id": 0, "start_game_time_seconds": 3.41,
                                "end_game_time_seconds": 3.68}
    assert trace.samples[0]["camera_pose"]["left"] == [0, 1, 0]


def test_missing_boundary_pose_keeps_time_and_round_tokens_reject_stale_telemetry():
    trace = ExecutionPoseTrace(capture_pose=True)
    trace.begin_action(1, 8.0)
    stale = {**event(trace, "sample", 1, life=1), "round_id": "old"}
    trace.accept(stale)
    trace.accept(event(trace, "sample", float("nan"), life=1))
    trace.accept(event(trace, "start", 0.13, pose=None, life=1))
    trace.accept(event(trace, "end", 0.41, pose=None, life=1))
    assert trace.samples == []
    assert trace.timings[0]["start_game_time_seconds"] == 8.13
    assert trace.timings[0]["end_game_time_seconds"] == pytest.approx(8.41)


def test_old_action_life_and_backwards_time_cannot_corrupt_current_trace():
    trace = ExecutionPoseTrace(capture_pose=True)
    trace.begin_action(0, 0)
    trace.begin_action(1, 5)
    trace.accept(event(trace, "start", 1, life=1))
    trace.accept(event(trace, "end", 0.5, life=1))
    trace.accept(event(trace, "sample", 2, life=0))
    trace.accept(event(trace, "end", 2, life=1))
    assert [s["game_time_seconds"] for s in trace.samples] == [6, 7]
    assert trace.timings[1]["end_game_time_seconds"] == 7


def test_trace_has_no_eight_sample_limit_and_time_only_mode_omits_poses():
    trace = ExecutionPoseTrace(capture_pose=True)
    trace.begin_action(0, 0)
    for time in range(30):
        trace.accept(event(trace, "sample", time))
    assert len(trace.samples) == 30
    no_pose = ExecutionPoseTrace(capture_pose=False)
    no_pose.begin_action(0, 0)
    no_pose.accept(event(no_pose, "start", 1))
    no_pose.accept(event(no_pose, "end", 2))
    assert no_pose.samples == []
    assert no_pose.timings[0] == {"life_id": 0, "start_game_time_seconds": 1,
                                  "end_game_time_seconds": 2}


class TraceConsole:
    def __init__(self):
        self.events, self.commands = [], []
        self.time = 0.0
        self.active = None

    def emit(self, phase, pose=POSE):
        if self.active is None:
            return
        round_id, index, life, capture = self.active
        self.events.append({"event_type": "execution_pose", "round_id": round_id,
                            "action_index": index, "life_id": life, "phase": phase,
                            "life_time": self.time, "camera_pose": pose if capture else None})

    def command(self, text):
        self.commands.append(text)
        if "PoseTrace.BeginAction(" in text:
            args = text.split("BeginAction(", 1)[1].rsplit(")", 1)[0]
            self.active = json.loads("[" + args + "]")
            self.emit("start")
        elif "PoseTrace.EndAction()" in text:
            self.emit("end")
            self.active = None
        return ""

    def poll_raw_text(self):
        return ""

    def poll_events(self):
        events, self.events = self.events, []
        return events


def environment(*, death=False, feedback=True, geometry=True):
    console, calls = TraceConsole(), []

    def execute(action, **kwargs):
        console.time += 1.13
        console.emit("sample")
        console.time += 0.42
        if death:
            # The engine closes the action before EndLifeTimer/player_death.
            console.emit("end")
            console.active = None
            console.events.append({"event_type": "player_death", "life_time": console.time})
        return ControlResult(True, "inputs completed")

    def restore(*args, **kwargs):
        calls.append("reload")
        console.time = 0.0
        console.active = None

    runtime = SimpleNamespace(console=console, resume=lambda: calls.append("resume"),
                              setpause=lambda: calls.append("pause"))
    executor = SimpleNamespace(execute=execute, release_inputs=lambda: calls.append("release"))
    config = PortalBenchEnvConfig(Path("unused"), observation=ObservationConfig(
        perception=True, geometry_3d=geometry, execution_feedback=feedback))
    env = PortalBenchEnv(runtime, config, executor)
    env.record = BenchmarkRecord(map_id="test/trace")
    env.lifecycle = SimpleNamespace(restore_after_player_death=restore)
    return env, console, calls


def test_environment_streams_round_trace_without_extra_pauses_or_game_events():
    env, console, calls = environment()
    env.begin_action_trace()
    for _ in range(2):
        assert env.step(Action("wait", {"seconds": 2})).ok
    samples = env.finish_action_trace()
    assert [s["game_time_seconds"] for s in samples] == pytest.approx([0, 1.13, 1.55, 2.68, 3.1])
    assert env.last_action_timing["start_game_time_seconds"] == pytest.approx(1.55)
    assert env.last_action_timing["end_game_time_seconds"] == pytest.approx(3.1)
    assert calls == ["resume", "pause", "release"] * 2
    assert all("PoseTrace" in cmd for cmd in console.commands)
    assert env.record.current_life.events == []
    assert env._events == []
    env.begin_action_trace()
    assert env.last_action_timing is None
    assert env.finish_action_trace() == ()


def test_death_at_final_poll_closes_old_trace_before_reload_and_stops_action_list():
    env, console, calls = environment(death=True)
    env.begin_action_trace()
    result = env.step(Action("wait", {"seconds": 2}))
    assert not result.ok and "player died" in result.reason
    assert calls.count("reload") == 1
    samples = env.finish_action_trace()
    assert env.record.current_life_id == 1
    assert all(s["life_id"] == 0 for s in samples)
    assert samples[-1]["game_time_seconds"] == pytest.approx(1.55)
    assert env.last_action_timing["end_game_time_seconds"] == pytest.approx(1.55)
    # A fresh action in life 1 uses the cumulative clock, not the reloaded zero.
    env.begin_action_trace()
    env.step(Action("wait", {"seconds": 2}))
    assert env.last_action_timing["life_id"] == 1
    assert env.last_action_timing["start_game_time_seconds"] == pytest.approx(1.55)


@pytest.mark.parametrize("feedback, geometry", [(False, True), (True, False)])
def test_execution_and_geometry_permissions_gate_telemetry(feedback, geometry):
    env, console, _ = environment(feedback=feedback, geometry=geometry)
    env.begin_action_trace()
    env.step(Action("wait", {"seconds": 2}))
    assert env.finish_action_trace() is None
    if feedback:
        assert env.last_action_timing["start_game_time_seconds"] == 0
        assert env.last_action_timing["end_game_time_seconds"] == pytest.approx(1.55)
    else:
        assert env.last_action_timing is None
        assert console.commands == []


def test_rejected_action_has_no_execution_interval_or_samples():
    env, console, _ = environment()
    env.begin_action_trace()
    result = env.step(Action("wait", {"seconds": 2}), remaining_seconds=0)
    assert result.rejected
    assert env.last_action_timing is None
    assert env.finish_action_trace() == ()
    assert console.commands == []


def observation(step=0):
    return AgentObservation(np.zeros((8, 12, 3), dtype=np.uint8), step, step, 0, 300,
        segmentation={"image_size": [12, 8], "head_pose": POSE,
                      "horizontal_fov_degrees": 90, "vertical_fov_degrees": 60,
                      "objects": [], "player_velocity": [0, 0, 0]})


@pytest.mark.parametrize("feedback, geometry", [(True, True), (False, True), (True, False)])
def test_only_previous_round_is_published_with_unchanged_image_attachments(feedback, geometry):
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=geometry, execution_feedback=feedback))
    first = boundary.prepare(observation())
    assert "action_feedback" not in agent_message_payload(first)
    boundary.record_action(first, Action("wait", {"seconds": 1}), None)
    sample = {"life_id": 0, "game_time_seconds": 0.0, "camera_pose": POSE}
    boundary.record_pose_trace(first, [sample])
    second = boundary.prepare(observation(1))
    payload = agent_message_payload(second)
    assert "last_actions" not in payload and "pose_trace" not in payload
    assert ("pose_trace" in payload["action_feedback"]) == (feedback and geometry)
    assert payload["action_feedback"]["last_actions"][0]["action"]["name"] == "wait"
    assert len(payload["images"]) == 1
    assert boundary.prepare(observation(1)).pose_trace is None
    if feedback and geometry:
        assert payload["action_feedback"]["pose_trace"] == [sample]
    # Raw observations cannot inject geometry around the configured boundary.
    injected = replace(observation(1), pose_trace=(sample,))
    assert boundary.prepare(injected).pose_trace is None


@pytest.mark.parametrize("supervised", [False, True])
def test_action_list_trace_and_intervals_reach_next_decision_and_run_log(tmp_path, supervised):
    from pbench.env.benchmark.actions import ActionBatch
    from pbench.experiments.runner import ExpRunner
    from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config

    runtime, clock = Runtime(), Clock()
    config = make_config(tmp_path)
    config = replace(config, environment=replace(config.environment,
        observation=ObservationConfig(perception=True, geometry_3d=True)))

    class TracedEnvironment(AgentEnvironment):
        last_action_timing = None

        def begin_action_trace(self):
            self.trace = ExecutionPoseTrace(capture_pose=True)

        def step(self, action, **kwargs):
            self.trace.begin_action(0, 0)
            start = self.step_count * 0.25
            self.trace.accept(event(self.trace, "start", start))
            self.step_count += 1
            self.clock.now += 0.25
            self.trace.accept(event(self.trace, "end", start + 0.25))
            self.last_action_timing = self.trace.timings[self.trace.action_index]
            return self.executor.execute(action, **kwargs)

        def finish_action_trace(self):
            return tuple(self.trace.samples)

    batch = ActionBatch((Action("turn", {"direction": "right", "degrees": 5}),
                         Action("turn", {"direction": "left", "degrees": 5})))
    run = ExpRunner(runtime, config, agent=lambda obs: batch, monotonic=clock,
        supervised=supervised, agent_env_factory=lambda r, c, e: TracedEnvironment(r, c, e, clock))
    run.start()
    assert run.current_observation.pose_trace is None
    for round_index in range(2):
        run.infer_action()
        obs = run.execute_pending_action()
        payload = agent_message_payload(obs)
        base = round_index * 0.5
        feedback = payload["action_feedback"]
        assert "last_actions" not in payload and "pose_trace" not in payload
        assert "duration_seconds" not in json.dumps(feedback)
        assert [s["game_time_seconds"] for s in feedback["pose_trace"]] == [base, base + 0.25, base + 0.5]
        assert len(payload["images"]) == 1
        assert [a["execution"]["timing"]["start_game_time_seconds"]
                for a in feedback["last_actions"]] == [base, base + 0.25]
    summary = run.stop()
    records = [json.loads(line) for line in Path(summary["log_path"]).read_text().splitlines()]
    actions = [r for r in records if r["type"] == "action_result"]
    assert len(actions) == 2
    assert actions[-1]["action_feedback"] == payload["action_feedback"]
    assert "pose_trace" not in actions[-1] and "feedback" not in actions[-1]
    assert actions[-1]["action_feedback"]["last_actions"][1]["execution"]["timing"]["end_game_time_seconds"] == 1.0
