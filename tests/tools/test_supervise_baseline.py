from __future__ import annotations

from tests.support.experiment import Clock, Controller, Console, Runtime, AgentEnvironment, make_config
from dataclasses import replace
import numpy as np
import pytest

from pbench.env.benchmark.actions import ActionBatch, Action
from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.experiments.run_config import (
    EnvironmentConfig,
    ExperimentConfig,
    RunLoopConfig,
)
from pbench.experiments.runner import ExpRunner
from pbench.tools.supervise_baseline.server import (
    SupervisedExperimentRun,
    SupervisedRunState,
)
from pbench.control import ControlResult
from pbench.env.benchmark.observation import AgentObservation
from pbench.env.benchmark.record import BenchmarkRecord


def test_history_images_keep_their_observation_and_segmentation(tmp_path):
    from types import SimpleNamespace
    import cv2

    image_path = tmp_path / "first.png"
    original = np.zeros((80, 120, 3), dtype=np.uint8)
    assert cv2.imwrite(str(image_path), original)
    segmentation = {"objects": [{
        "bbox_label": 1,
        "entity_info": {"entity_index": 7, "targetname": "box", "prop_class": "prop_physics"},
        "bbox_2d": [0.2, 0.2, 0.8, 0.8],
    }]}
    run = SimpleNamespace(
        current_observation=AgentObservation(
            image=original, agent_step=0, env_step=0,
            elapsed_seconds=0, remaining_seconds=60, segmentation=segmentation,
        ),
        observation_image_path=str(image_path),
        snapshot=lambda: {},
    )
    state = SupervisedRunState(run, None)
    state.snapshot()
    rgb = state.observation_image("0:0")
    overlay = state.observation_image("0:0", segmentation=True)
    decoded = cv2.imdecode(np.frombuffer(overlay, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == original.shape
    assert np.any(decoded != original)

    next_path = tmp_path / "second.png"
    assert cv2.imwrite(str(next_path), np.full_like(original, 255))
    run.observation_image_path = str(next_path)
    run.current_observation = AgentObservation(
        image=original, agent_step=1, env_step=1,
        elapsed_seconds=1, remaining_seconds=59,
    )
    state.snapshot()
    assert state.observation_image("0:0") == rgb
    assert state.observation_image("0:0", segmentation=True) == overlay
    assert state.observation_image("1:1") != rgb
    with pytest.raises(FileNotFoundError):
        state.observation_image("1:1", segmentation=True)
    with pytest.raises(FileNotFoundError):
        state.observation_image("../../first.png")

    # Notebook frame references address saved observations by env_step alone.
    assert state.observation_image("0") == rgb
    assert state.observation_image("0", segmentation=True) == overlay
    assert state.observation_image("1") != rgb
    with pytest.raises(FileNotFoundError):
        state.observation_image("2")


def test_supervisor_overlay_doubles_bbox_glyphs_but_not_the_label(tmp_path):
    """The semantic overlay is supervisor-only: boxes and tags draw at twice
    the payload annotation scale, while the frame label stays byte-identical
    to what the agent received (game time included)."""
    from types import SimpleNamespace
    import cv2
    from pbench.control.perception.rendering import (
        draw_frame_label,
        draw_perception_bboxes,
        frame_label_bounds,
    )

    image_path = tmp_path / "frame.png"
    original = np.zeros((240, 320, 3), dtype=np.uint8)
    assert cv2.imwrite(str(image_path), original)
    segmentation = {"objects": [{
        "bbox_label": 1,
        "entity_info": {"entity_index": 7, "targetname": "box", "prop_class": "prop_physics"},
        "bbox_2d": [0.3, 0.4, 0.7, 0.8],
    }]}
    run = SimpleNamespace(
        current_observation=AgentObservation(
            image=original, agent_step=0, env_step=0, game_time_seconds=3.04,
            elapsed_seconds=0, remaining_seconds=60, segmentation=segmentation,
        ),
        observation_image_path=str(image_path),
        snapshot=lambda: {},
    )
    state = SupervisedRunState(run, None)
    state.snapshot()
    overlay = cv2.imdecode(
        np.frombuffer(state.observation_image("0:0", segmentation=True), np.uint8),
        cv2.IMREAD_COLOR)

    scale = overlay.shape[0] / 480
    labeled = draw_frame_label(
        original, life_id=0, env_step=0, game_time_seconds=3.04,
    )
    header = frame_label_bounds(
        (overlay.shape[1], overlay.shape[0]), life_id=0, env_step=0,
        game_time_seconds=3.04,
    )
    payload_render = draw_perception_bboxes(
        segmentation, labeled, reserved_label_regions=(header,),
        draw_bbox_type="2d", annotation_scale=scale,
    )

    assert np.array_equal(overlay[:header[3]], payload_render[:header[3]])

    def yellow_pixels(image):
        # bbox_label 1 maps to palette yellow: (0,255,255) in BGR.
        return int(((image[:, :, 0] < 100) & (image[:, :, 1] > 200)
                    & (image[:, :, 2] > 200)).sum())

    assert yellow_pixels(overlay) > yellow_pixels(payload_render) * 2














def test_supervised_run_waits_between_decision_and_execution(tmp_path):
    clock = Clock()
    runtime = Runtime()
    agent_calls = []

    def agent(observation):
        agent_calls.append(observation)
        clock.now += 3.0
        return ActionBatch.from_value({"name": "turn", "arguments": {"direction": "right", "degrees": 10}})

    run = ExpRunner(
        runtime,
        make_config(tmp_path),
        agent=agent,
        monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: AgentEnvironment(
            runtime, config, executor, clock
        ),
        supervised=True,
    )
    run.start()

    clock.now += 100.0
    assert run.elapsed_seconds() == 0.0

    decision = run.infer_action()

    assert decision.action.actions[0].name == "turn"
    assert run.phase == "action_ready"
    assert runtime.controller.calls == []
    assert len(agent_calls) == 1
    assert run.elapsed_seconds() == 0.0

    clock.now += 50.0
    assert run.elapsed_seconds() == 0.0

    run.execute_pending_action()
    summary = run.finish()

    assert runtime.controller.calls == [("turn", "right", 10.0)]
    assert summary["completed"] is True
    assert summary["elapsed_seconds"] == 2.0
    assert summary["agent_time_seconds"] == 153.0
    assert summary["model_inference_seconds"] == 3.0


def test_supervised_web_state_exposes_real_observation_and_pending_action(tmp_path):
    clock = Clock()
    runtime = Runtime()

    class Agent:
        last_raw_response = None

        def __call__(self, _observation):
            self.last_raw_response = {
                "observation": "A corridor is visible.",
                "reasoning": "Turn toward it.",
                "action": {
                    "name": "turn",
                    "arguments": {"direction": "left", "degrees": 15},
                },
            }
            return self.last_raw_response["action"]

    run = ExpRunner(
        runtime,
        make_config(tmp_path),
        agent=Agent(),
        monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: AgentEnvironment(
            runtime, config, executor, clock
        ),
        supervised=True,
    )
    state = SupervisedRunState(run, runtime)
    state.start()

    initial = state.snapshot()
    assert initial["phase"] == "observation_ready"
    assert initial["observation"]["image_available"] is True

    decided = state.infer_action()
    assert decided["phase"] == "action_ready"
    assert decided["decision"]["action"]["actions"][0]["name"] == "turn"
    assert decided["decision"]["debug"]["last_raw_response"]["reasoning"] == "Turn toward it."
    assert runtime.controller.calls == []

    finished = state.execute_action()
    assert finished["phase"] == "finished"
    assert finished["summary"]["completed"] is True
    assert runtime.controller.calls == [("turn", "left", 15.0)]

    state.close()
    assert runtime.closed is True


def test_supervised_run_prepares_game_and_attaches_segmentation(tmp_path, monkeypatch):
    monkeypatch.setattr("pbench.tools.supervise_baseline.server.time.sleep", lambda _: None)
    clock = Clock()
    runtime = Runtime()

    class LoopEnvironment(AgentEnvironment):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.clock.now += 2.0
            self.step_count += 1
            return self.executor.execute(
                action,
                remaining_seconds=remaining_seconds,
            )

    config = make_config(tmp_path)
    config = replace(config, environment=replace(
        config.environment, observation=replace(config.environment.observation, perception=True,
                             geometry_3d=True)
    ))
    run = SupervisedExperimentRun(
        runtime,
        config,
        agent=lambda _observation: {"name": "turn", "arguments": {"direction": "right", "degrees": 10}},
        monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: LoopEnvironment(
            runtime, config, executor, clock
        ),
        supervised=True,
    )

    first = run.start()

    capture_events = [
        ("console", "setpause"),
        ("verify", "time"),
        ("verify", "time"),
        ("window", "activate"),
        ("console", "gameui_hide; setpause"),
        ("verify", "time"),
        ("capture", "rgb"),
        ("verify", "time"),
        ("capture", "segmentation"),
        ("verify", "time"),
        ("console", "setpause"),
        ("console", "gameui_activate; setpause"),
    ]
    assert runtime.events == capture_events
    assert first.segmentation["image_size"] == [6, 4]
    assert runtime.controller.calls == [
        ("get_scene_perception", (6, 4), False, False)]

    run.infer_action()
    run.execute_pending_action()

    assert runtime.events == capture_events + [
        ("window", "activate"),
        ("console", "gameui_hide; setpause"),
    ] + capture_events
    assert runtime.controller.calls == [
        ("get_scene_perception", (6, 4), False, False),
        ("turn", "right", 10.0),
        ("get_scene_perception", (6, 4), False, False),
    ]
    assert run.current_observation.segmentation["image_size"] == [6, 4]
    run.stop()


def test_portal_truth_refresh_precedes_capture_pause_barrier(tmp_path, monkeypatch):
    monkeypatch.setattr("pbench.tools.supervise_baseline.server.time.sleep", lambda _: None)
    runtime = Runtime()
    clock = Clock()

    class ProbingEnvironment(AgentEnvironment):
        def refresh_portal_truth(self):
            # Engine detector I/O needs simulation, even at the first frame.
            self.runtime.events.append(("probe", "portal_truth"))
            self.runtime.console.paused = False
            self.runtime.console.game_time += 2 / 60
            self.runtime.setpause()

        def step(self, action, *, remaining_seconds=None, resolved=None):
            return self.executor.execute(action, remaining_seconds=remaining_seconds)

    config = make_config(tmp_path)
    config = replace(config, environment=replace(
        config.environment, observation=replace(config.environment.observation, perception=True)
    ))
    run = SupervisedExperimentRun(
        runtime, config,
        agent=lambda _: {"name": "turn", "arguments": {"direction": "right", "degrees": 10}},
        monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: ProbingEnvironment(
            runtime, config, executor, clock),
        supervised=True,
    )
    try:
        for round_index in range(2):
            if round_index == 0:
                observation = run.start()
            else:
                run.infer_action()
                run.execute_pending_action()
                observation = run.current_observation
            assert observation.segmentation is not None
            assert runtime.console.game_time == pytest.approx(10 + (round_index + 1) * 2 / 60)
            assert run._capture_time == pytest.approx(runtime.console.game_time, abs=1e-9)
            events = runtime.events
            probe_index = max(i for i, event in enumerate(events)
                              if event == ("probe", "portal_truth"))
            time_index = next(i for i in range(probe_index + 1, len(events))
                              if events[i] == ("verify", "time"))
            rgb_index = next(i for i in range(probe_index + 1, len(events))
                             if events[i] == ("capture", "rgb"))
            segmentation_index = next(i for i in range(probe_index + 1, len(events))
                                      if events[i] == ("capture", "segmentation"))
            assert probe_index < time_index < rgb_index < segmentation_index
    finally:
        run.stop()


@pytest.mark.parametrize("failure", ["pause", "missing_time", "invalid_time", "ui", "rgb", "segmentation", "rgb_drift", "drift"])
def test_capture_failure_discards_observation_and_restores_ui(tmp_path, monkeypatch, failure):
    monkeypatch.setattr("pbench.tools.supervise_baseline.server.time.sleep", lambda _: None)
    runtime = Runtime()
    clock = Clock()
    command = runtime.console.command
    time_reads = 0

    def controlled_command(value, **kwargs):
        nonlocal time_reads
        if "__PBENCH_SUPERVISED_TIME__" in value:
            time_reads += 1
            if failure == "missing_time":
                return ""
            if failure == "invalid_time":
                return "__PBENCH_SUPERVISED_TIME__nan"
            if (failure == "pause" and time_reads == 2
                    or failure == "ui" and time_reads == 3
                    or failure == "rgb_drift" and time_reads == 4
                    or failure == "drift" and time_reads == 5):
                return "__PBENCH_SUPERVISED_TIME__11.000000000"
        return command(value, **kwargs)

    monkeypatch.setattr(runtime.console, "command", controlled_command)
    config = make_config(tmp_path)
    config = replace(config, environment=replace(
        config.environment, observation=replace(config.environment.observation, perception=True,
                             geometry_3d=True)
    ))
    environment = AgentEnvironment(runtime, config, None, clock)

    def fail_capture(*args, **kwargs):
        raise RuntimeError("capture failed")

    if failure == "rgb":
        monkeypatch.setattr(environment, "observe", fail_capture)
    if failure == "segmentation":
        monkeypatch.setattr(runtime.controller, "get_scene_perception", fail_capture)
    run = SupervisedExperimentRun(
        runtime, config, agent=lambda _: None, monotonic=clock,
        agent_env_factory=lambda *args: environment, supervised=True,
    )
    try:
        with pytest.raises(RuntimeError):
            run.start()
        assert run.current_observation is None
        assert run.observation_image_path is None
        assert runtime.events[-1] == ("console", "gameui_activate; setpause")
        if failure in {"pause", "missing_time", "invalid_time", "ui"}:
            assert ("capture", "rgb") not in runtime.events
        assert '"type": "observation"' not in run.log_path.read_text(encoding="utf-8")
    finally:
        run.stop()


def test_capture_without_segmentation_still_restores_ui(tmp_path, monkeypatch):
    monkeypatch.setattr("pbench.tools.supervise_baseline.server.time.sleep", lambda _: None)
    runtime = Runtime()
    clock = Clock()
    run = SupervisedExperimentRun(
        runtime, make_config(tmp_path), agent=lambda _: None, monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: AgentEnvironment(runtime, config, executor, clock),
        supervised=True,
    )
    try:
        assert run.start().segmentation is None
        assert runtime.controller.calls == []
        assert runtime.events[-1] == ("console", "gameui_activate; setpause")
    finally:
        run.stop()


@pytest.mark.parametrize("run_type", [ExpRunner, SupervisedExperimentRun])
def test_agent_and_web_receive_bbox_without_projected_edges(tmp_path, monkeypatch, run_type):
    import json

    monkeypatch.setattr("pbench.tools.supervise_baseline.server.time.sleep", lambda _: None)
    runtime = Runtime()
    clock = Clock()
    raw = {"snapshot_id": "test", "image_size": [6, 4],
           "head_pose": {"position": [0, 0, 64], "forward": [1, 0, 0], "up": [0, 0, 1]},
           "player_velocity": [0, 0, 0],
           "horizontal_fov_degrees": 106.260205,
           "vertical_fov_degrees": 83.267079,
           "objects": [{
        "bbox_label": 1,
        "entity_info": {"entity_index": 7, "targetname": "box", "prop_class": "prop_physics"},
        "segments": [[[0.1, 0.2], [0.8, 0.9]]],
        "bbox_2d": [0.1, 0.2, 0.8, 0.9],
        "bbox_3d": {"center": [100, 0, 0], "half_axes": [[10, 0, 0], [0, 10, 0], [0, 0, 10]]},
    }]}
    monkeypatch.setattr(runtime.controller, "get_scene_perception", lambda size, **kwargs: raw)
    config = make_config(tmp_path)
    config = replace(config, environment=replace(
        config.environment, observation=replace(config.environment.observation, perception=True,
                             geometry_3d=True)
    ))
    received = []

    def agent(observation):
        received.append(observation)
        return {"name": "turn", "arguments": {"direction": "right", "degrees": 10}}

    run = run_type(
        runtime, config, agent=agent, monotonic=clock,
        agent_env_factory=lambda runtime, config, executor: AgentEnvironment(runtime, config, executor, clock),
        supervised=True,
    )
    state = SupervisedRunState(run, runtime)
    try:
        state.start()
        state.infer_action()
        published = state.snapshot()["observation"]["perception"]
        assert received[0].perception == published
        assert "segments" not in json.dumps(published)
        assert published["exteroception"]["objects"][0]["bbox_2d"] == [0.1, 0.2, 0.8, 0.9]
        assert published["exteroception"]["objects"][0]["bbox_3d"] == {
            "center": [100, 0, 0], "half_axes": [[10, 0, 0], [0, 10, 0], [0, 0, 10]]}
        expected_pose = {**raw["head_pose"], "left": [0, 1, 0]}
        assert received[0].head_pose == published["proprioception"]["camera_pose"] == expected_pose
        assert "head_pose" not in state.snapshot()["observation"]
        assert "segments" in raw["objects"][0]
        records = [json.loads(line) for line in run.log_path.read_text(encoding="utf-8").splitlines()]
        saved = next(record for record in records if record["type"] == "observation")
        assert saved["perception"] == published
        assert saved["perception"]["proprioception"]["camera_pose"] == expected_pose
        assert "head_pose" not in saved
        assert state.observation_image("0:0", segmentation=True).startswith(b"\x89PNG")
    finally:
        state.close()


def test_seen_debug_panel_shows_yaml_names_and_new_entries():
    from types import SimpleNamespace

    record = BenchmarkRecord(map_id="test")
    record.freeze_map_spec({"seen": [
        {"id": "weighted_cube", "targetname": "@cube_1", "classname": "prop_weighted_cube"},
        {"id": "exit_button", "targetname": "@button_exit", "classname": "prop_button"},
    ]})
    record.current_life.seen.append("@cube_1")
    run = SimpleNamespace(
        environment=SimpleNamespace(record=record),
        env_step=3,
        current_observation=None,
        observation_image_path=None,
        snapshot=lambda: {},
    )
    state = SupervisedRunState(run, None)
    first = state.snapshot()["seen_debug"]
    assert first["env_step"] == 3
    assert first["seen"] == [{
        "name": "weighted_cube", "targetname": "@cube_1",
        "life_id": 0, "first_env_step": 3, "new": True,
    }]
    assert first["new_seen"] == first["seen"]

    # A later observation adds a second entity: only it is new; the first
    # keeps its original first-seen step and gains its YAML name too.
    run.env_step = 7
    record.current_life.seen.append("@button_exit")
    second = state.snapshot()["seen_debug"]
    assert [entry["new"] for entry in second["seen"]] == [False, True]
    assert second["seen"][0]["first_env_step"] == 3
    assert second["seen"][1]["first_env_step"] == 7
    assert second["seen"][1]["name"] == "exit_button"
    assert second["seen"][1]["life_id"] == 0

    # Entities without a YAML alias fall back to the engine targetname.
    record.current_life.seen.append("@unnamed_thing")
    third = state.snapshot()["seen_debug"]
    assert third["seen"][2] == {
        "name": "@unnamed_thing", "targetname": "@unnamed_thing",
        "life_id": 0, "first_env_step": 7, "new": True,
    }


def test_manual_panel_submits_composites_only_on_grounded_control_runs():
    from types import SimpleNamespace

    from pbench.tools.supervise_baseline.server import SupervisedRunState

    def make_state(grounded_control: bool):
        executed = []
        run = SimpleNamespace(
            config=SimpleNamespace(
                run=SimpleNamespace(grounded_control=grounded_control,
                                    max_actions_per_decision=5)),
            phase="observation_ready",
            current_observation=SimpleNamespace(frame_ref="frame-1", env_step=3),
            observation_image_path=None,
            run_dir=None,
            summary=None,
            is_finished=False,
            pending_decision=None,
            _write=lambda record: None,
            snapshot=lambda: {},
            execute_pending_action=lambda: executed.append(True),
        )
        return SupervisedRunState(run, Runtime()), executed

    payload = {"frame_ref": "frame-1", "actions": [
        {"name": "climb_stairs", "arguments": {"obj_frame_id": 2}},
    ]}

    extended, executed = make_state(True)
    assert extended.execute_selected(payload)["busy"] is None
    assert executed == [True]

    atomic, executed = make_state(False)
    with pytest.raises(ValueError, match="unsupported action"):
        atomic.execute_selected(payload)
    assert executed == []


@pytest.mark.parametrize("limit,count,accepted", [(5, 5, True), (2, 2, True), (2, 3, False)])
def test_manual_action_list_obeys_configured_limit(limit, count, accepted):
    from types import SimpleNamespace

    recorded = []
    run = SimpleNamespace(
        config=SimpleNamespace(run=SimpleNamespace(
            grounded_control=True, max_actions_per_decision=limit)),
        phase="observation_ready",
        current_observation=SimpleNamespace(frame_ref="frame-1", env_step=3),
        observation_image_path=None, run_dir=None, summary=None,
        is_finished=False, pending_decision=None,
        _write=recorded.append, snapshot=lambda: {},
    )
    executed = []
    run.execute_pending_action = lambda: executed.append(run.pending_decision)
    state = SupervisedRunState(run, Runtime())
    actions = [{"name": "turn", "arguments": {"direction": "right", "degrees": i + 1}}
               for i in range(count)]
    payload = {"frame_ref": "frame-1", "actions": actions}
    if accepted:
        state.execute_selected(payload)
        assert len(executed) == 1
        assert [action.arguments["degrees"] for action in executed[0].action.actions] == list(range(1, count + 1))
        assert recorded[0]["action"] == payload
    else:
        with pytest.raises(ValueError):
            state.execute_selected(payload)
        assert executed == []
        assert run.phase == "observation_ready"
        assert run.pending_decision is None
        assert recorded == []
