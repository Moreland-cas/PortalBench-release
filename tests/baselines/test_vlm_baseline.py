from __future__ import annotations

import json
from dataclasses import replace
import numpy as np
import pytest

from types import SimpleNamespace

from pbench.env.benchmark.actions import Action
from pbench.control.actions import ActionDispatch, ActionExecutor, get_action_catalog
from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.experiments.run_config import (
    EnvironmentConfig,
    ExperimentConfig,
    RunLoopConfig,
)
from pbench.experiments.runner import ExpRunner, create_agent, run_experiment
from pbench.experiments.run_config import load_experiment_config
from pbench.harnesses.pbench_baseline_harness.prompts import DEFAULT_GOAL, AGENT_PROTOCOL_VERSION
from pbench.control import EGOCENTRIC_ACTION_SPECS, ControlResult
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.observation import ObservationConfig
from pbench.env.benchmark.record import BenchmarkRecord


class FakeGameController:
    def __init__(self):
        self.calls = []
        self.pcontrol = SimpleNamespace()

    def turn(self, direction, degrees):
        self.calls.append(("turn", direction, degrees))
        return ControlResult(True, "turned")

    def resolve_frame_id(self, obj_frame_id):
        assert obj_frame_id == 3
        return 3

    def approach_and_pick_up(self, *, entity_info):
        self.calls.append(("approach_and_pick_up", entity_info))
        return ControlResult(True, "cube picked up")

    def move_towards_for_duration(self, point, duration_s):
        self.calls.append(("move_towards_for_duration", tuple(point), duration_s))
        return ControlResult(True, "moved")

    def wait(self, seconds):
        self.calls.append(("wait", seconds))
        return ControlResult(True, "waited")


def test_vlm_catalog_contains_only_atomic_actions():
    names = {item["name"] for item in get_action_catalog()}
    assert names == {spec.name for spec in EGOCENTRIC_ACTION_SPECS}
    for expected in ("move_for_duration", "press_button", "pick_up", "drop", "fire_portal",
                     "jump", "turn", "level_view", "look_up", "look_down",
                     "wait"):
        assert expected in names
    assert names.isdisjoint(
        {
            "move_left",
            "move_right",
            "move_back",
            "shoot_left",
            "shoot_right",
            "move_to_world_point",
        }
    )


def test_vlm_dispatches_validated_high_level_action():
    controller = FakeGameController()
    result = ActionDispatch(controller).execute(
        Action("turn", {"direction": "right", "degrees": 20})
    )

    assert result == ControlResult(True, "turned")
    assert controller.calls == [("turn", "right", 20.0)]


def test_vlm_dispatches_selected_frame_object_action():
    controller = FakeGameController()
    result = ActionDispatch(controller).execute({
        "name": "approach_and_pick_up",
        "arguments": {"obj_frame_id": 3},
    })

    assert result.ok
    assert controller.calls == [("approach_and_pick_up", 3)]


def test_vlm_dispatches_world_point_movement_duration():
    controller = FakeGameController()
    result = ActionDispatch(controller).execute({
        "name": "move_towards_for_duration",
        "arguments": {"point": [128.0, -64.0, 0.0], "duration_s": 1.5},
    })

    assert result.rejected
    assert controller.calls == []


def test_vlm_world_point_movement_rejects_string_duration_before_execution():
    controller = FakeGameController()
    result = ActionDispatch(controller).execute({
        "name": "move_towards_for_duration",
        "arguments": {"point": [0.0, 0.0, 0.0], "duration_s": "1.5"},
    })

    assert not result.ok
    assert controller.calls == []


def test_vlm_rejects_removed_v47_extended_actions():
    controller = FakeGameController()
    for name, arguments in (
        ("move_forward", {"seconds": 1.0}),
        ("drop_cube", {}),
        ("execute_input_sequence",
         {"segments": [{"seconds": 0.1}]}),
        ("pickup_nearest_cube", {}),
    ):
        result = ActionDispatch(controller).execute(
            {"name": name, "arguments": arguments})
        assert not result.ok and result.rejected, name
    assert controller.calls == []


def test_vlm_rejects_low_level_or_unexpected_arguments():
    executor = ActionDispatch(FakeGameController())

    low_level = executor.execute({"name": "move_left", "arguments": {}})
    unexpected = executor.execute(
        {
            "name": "turn",
            "arguments": {"direction": "left", "degrees": 5, "pixels": 100},
        }
    )

    assert not low_level.ok
    assert "unsupported action" in low_level.reason
    assert not unexpected.ok
    assert "unsupported arguments" in unexpected.reason


class FakeBaselineEnv:
    def __init__(self, controller):
        self.controller = controller
        self.pause_count = 0
        self.resume_count = 0
        self.console = FakeConsole()

    def create_game_controller(self, *, ensure_vscript=True):
        self.ensure_vscript = ensure_vscript
        return self.controller

    def capture_rgb(self):
        return np.zeros((4, 6, 3), dtype=np.uint8)

    def setpause(self):
        self.pause_count += 1

    def resume(self):
        self.resume_count += 1


class FakeBaselineAgent:
    def __init__(self):
        self.observations = []

    def __call__(self, obs):
        self.observations.append(obs)
        return Action(
            "turn",
            {"direction": "right", "degrees": 10},
        )


class FakeConsole:
    def __init__(self):
        self.poll_count = 0

    def command(self, _command, **_kwargs):
        return ""

    def poll_raw_text(self):
        return "turned console feedback" if self.poll_count else ""

    def poll_events(self):
        self.poll_count += 1
        if self.poll_count == 2:
            return [
                {"event_type": "seen", "seen_entity": "cube-1"},
                {"event_type": "predicate", "predicate_name": "IsHeld"},
            ]
        if self.poll_count == 3:
            return [{"event_type": "progress", "progress_id": "solved"}]
        return []


class FakeLifecycle:
    def restore_after_player_death(self, *_args, **_kwargs):
        raise AssertionError("unexpected death")


class FakeAgentEnv:
    def __init__(self, env, config, executor):
        self.env = env
        self.executor = executor
        self.completed = False
        self.step_count = 0
        self.record = BenchmarkRecord(map_id="test/map")

    def prepare(self, *, python_time_limit_seconds, run_id=None):
        self.record.time_limit_seconds = python_time_limit_seconds
        if run_id is not None:
            self.record.run_id = run_id
        return self.record

    def configure_time_sources(self, **sources):
        self.time_sources = sources

    def observe(self, **values):
        return AgentObservation(
            image=self.env.capture_rgb(),
            console_delta="turned console feedback" if self.step_count else "",
            new_events=(),
            seen_objects=("cube-1",) if self.step_count else (),
            predicate_history=(
                ({"event_type": "predicate", "predicate_name": "IsHeld"},)
                if self.step_count
                else ()
            ),
            progress_history=(),
            **values,
        )

    def step(self, action, *, remaining_seconds=None, resolved=None):
        self.step_count += 1
        result = self.executor.execute(action, remaining_seconds=remaining_seconds)
        if self.step_count == 2:
            self.completed = True
        return result

    def finish(self, elapsed_seconds, output_path):
        self.record.end_current_life(elapsed_seconds, append_next=False)
        self.record.save_json(output_path)
        return output_path


def experiment_config(tmp_path):
    return ExperimentConfig(
        runtime_config=tmp_path / "runtime.yaml",
        environment=EnvironmentConfig(
            map_yaml=tmp_path / "map.yaml",
        ),
        agent=AgentConfig(method="fake", goal="solve"),
        run=RunLoopConfig(
            time_limit_seconds=600.0,
            output_dir=tmp_path,
        ),
    )


@pytest.mark.parametrize("managed_run_id", [None, "assigned-before-launch"])
def test_vlm_runner_consumes_environment_prepared_observation(tmp_path, managed_run_id):
    controller = FakeGameController()
    env = FakeBaselineEnv(controller)
    agent = FakeBaselineAgent()
    config = experiment_config(tmp_path)
    config = replace(config, run=replace(config.run, run_id=managed_run_id))
    summary = run_experiment(
        env,
        config,
        agent=agent,
        agent_env_factory=FakeAgentEnv,
    )

    assert summary["completed"] is True
    assert summary["env_step"] == 2
    manifest = json.loads(
        next(tmp_path.glob("*/manifest.json")).read_text(encoding="utf-8")
    )
    from pbench.experiments.provenance import manifest_experiment
    experiment = manifest_experiment(manifest, next(tmp_path.glob("*/manifest.json")).parent)
    assert experiment["agent"]["method"] == "fake"
    assert manifest["agent_protocol_version"] == AGENT_PROTOCOL_VERSION
    assert "source_sha256" not in manifest["source"] and "commit" not in manifest["source"]
    run_dir = next(tmp_path.glob("*/manifest.json")).parent
    events = json.loads((run_dir / "events.json").read_text(encoding="utf-8"))
    records = [json.loads(line) for line in (run_dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events["schema_version"] == 4
    assert events["run"]["run_id"] == manifest["run_id"] == summary["run_id"]
    assert {record["run_id"] for record in records} == {manifest["run_id"]}
    if managed_run_id is not None:
        assert manifest["run_id"] == managed_run_id
    assert experiment["agent"]["settings"]["model"]["proxy_url"] is None
    assert controller.calls == [
        ("turn", "right", 10.0),
        ("turn", "right", 10.0),
    ]
    assert len(agent.observations) == 2
    next_obs = agent.observations[1]
    last_actions = next_obs.last_actions
    assert [record["action"]["name"] for record in last_actions] == ["turn"]
    assert last_actions[0]["execution"] == {"status": "completed", "detail": "turned"}
    assert next_obs.env_step == agent.observations[0].env_step + 1
    assert next_obs.last_actions is not None
    assert agent.observations[0].last_actions is None
    assert next_obs.console_delta == ""
    assert next_obs.seen_objects == ()
    assert next_obs.predicate_history == ()


def test_baseline_methods_are_loaded_by_directory_name():
    agent = create_agent(
        AgentConfig(method="pbench_baseline_harness", goal="test goal", settings={})
    )

    assert agent.__class__.__module__ == "pbench.harnesses.pbench_baseline_harness.agent"


def test_unknown_baseline_method_has_actionable_error():
    config = AgentConfig(method="missing", goal="test goal")

    with pytest.raises(ValueError, match="unknown harness: missing"):
        create_agent(config)


def test_experiment_config_requires_map_yaml_and_defaults_to_paper_budget(tmp_path):
    runtime_yaml = tmp_path / "runtime.yaml"
    runtime_yaml.write_text("runtime: {}\n", encoding="utf-8")
    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: pbench_baseline_harness\n",
        encoding="utf-8",
    )

    config = load_experiment_config(config_yaml)

    assert config.environment.map_yaml == map_yaml.resolve()
    assert config.runtime_config == runtime_yaml.resolve()
    assert config.run.time_limit_seconds == 300.0
    assert config.run.max_interactions == 300 and config.run.max_model_calls is None
    assert config.run.count_agent_time is False
    assert "history_limit" not in config.agent.settings
    assert config.agent.settings["memory_budget"]["enabled"] is True
    assert config.agent.settings["memory_budget"]["max_chars"] == 4096
    assert config.agent.settings["memory_budget"]["max_images"] == 5
    assert config.environment.observation.bbox_render_mode == "2d"
    assert config.agent.goal == DEFAULT_GOAL
    assert create_agent(config.agent).system_prompt.count(DEFAULT_GOAL) == 1


def test_experiment_config_rejects_missing_map_yaml(tmp_path):
    runtime_yaml = tmp_path / "runtime.yaml"
    runtime_yaml.write_text("runtime: {}\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\nenvironment: {}\nagent:\n  method: pbench_baseline_harness\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="environment.map_yaml is required"):
        load_experiment_config(config_yaml)


def _write_config(tmp_path, observation_lines):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        f"agent_input:\n{observation_lines}"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("value", ["true", "false"])
def test_stable_identity_is_automatic_and_not_a_yaml_switch(tmp_path, value):
    path = _write_config(tmp_path, f"  perception: true\n  stable_object_ids: {value}\n")
    with pytest.raises(ValueError, match="stable_object_ids"):
        load_experiment_config(path)
    path = _write_config(tmp_path, "  perception: true\n")
    assert load_experiment_config(path).environment.observation.stable_object_ids


@pytest.mark.parametrize("legacy", ["memory: true", "object_memory: true", "history_length: 1"])
def test_harness_managed_history_and_object_memory_are_rejected(tmp_path, legacy):
    path = _write_config(tmp_path, f"  {legacy}\n")
    with pytest.raises(ValueError, match="removed"):
        load_experiment_config(path)


def test_memory_budget_is_configurable_without_perception(tmp_path):
    path = _write_config(tmp_path, "  memory:\n    enabled: true\n    max_chars: 800\n    max_images: 2\n")
    config = load_experiment_config(path)
    options = config.environment.observation
    assert config.agent.settings["memory_budget"]["enabled"] and config.agent.settings["memory_budget"]["max_chars"] == 800
    assert config.agent.settings["memory_budget"]["max_images"] == 2 and not options.perception


@pytest.mark.parametrize("key", ["perception"])
def test_stable_ids_with_perception_configure_agent_prompts(tmp_path, key):
    path = _write_config(
        tmp_path,
        f"  {key}: true\n",
    )
    config = load_experiment_config(path)
    assert config.environment.observation.perception
    assert "segmentation" not in config.environment.observation.__dict__
    assert config.environment.observation.stable_object_ids
    agent = create_agent(config.agent)
    # The prompt assembles from the run's flags (v49): the stable-id bullet
    # appears, and the 3D box sentence stays out while geometry_3d is off.
    assert "- obj_global_id:" in agent.system_prompt
    assert "half_axes" not in agent.system_prompt
    assert "bbox_2d" in agent.system_prompt


def test_experiment_config_loads_3d_bbox_render_mode(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        "agent_input:\n  perception: true\n  geometry_3d: true\n"
        "supervisor:\n  bbox_render_mode: 3d\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8",
    )
    observation = load_experiment_config(path).environment.observation
    assert observation.bbox_render_mode == "3d"
    assert observation.geometry_3d is True


@pytest.mark.parametrize("current,legacy", [
    ("perception", "semantic_info"), ("perception", "segmentation"),
    ("geometry_3d", "perception_3d"),
    ("event_feedback", "events")])
def test_config_rejects_conflicting_observation_aliases(tmp_path, current, legacy):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        f"agent_input:\n  {current}: true\n  {legacy}: false\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown key"):
        load_experiment_config(path)


@pytest.mark.parametrize("removed", ["subgoal_hints", "subgoals"])
def test_config_rejects_removed_subgoal_hint_keys(tmp_path, removed):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        f"agent_input:\n  {removed}: true\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")
    with pytest.raises(ValueError, match="plan channel replaced subgoal hints"):
        load_experiment_config(path)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_config_loads_solution_language(tmp_path, language):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        "agent_input:\n  perception: true\n"
        "  layout_3d: true\n  solution_plan: true\n"
        f"  solution_language: {language}\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")

    config = load_experiment_config(path)

    assert config.environment.observation.solution_language == language


def test_plan_channel_requires_layout_3d(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        "agent_input:\n  perception: true\n"
        "  layout_3d: false\n  solution_plan: true\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")
    with pytest.raises(ValueError, match="plan requires layout_3d"):
        load_experiment_config(path)


def test_observation_config_uses_current_public_names(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        "agent_input:\n  perception: true\n  event_feedback: true\n"
        "  layout_3d: true\n  solution_plan: true\n  memory: {enabled: false}\n"
        "agent:\n  method: pbench_baseline_harness\n", encoding="utf-8")
    config = load_experiment_config(path)
    options = config.environment.observation
    assert options.perception and options.event_feedback and options.stable_object_ids
    assert options.solution_plan and options.layout_3d
    assert config.agent.settings["memory_budget"]["enabled"] is False


@pytest.mark.parametrize("removed", ["semantic_info", "segmentation", "events",
                                    "perception_3d", "event_grounding"])
def test_old_observation_fields_are_rejected(tmp_path, removed):
    path = _write_config(tmp_path, f"  {removed}: true\n")
    with pytest.raises(ValueError, match="unknown key"):
        load_experiment_config(path)


def test_experiment_config_rejects_non_mapping_agent_model(tmp_path):
    runtime_yaml = tmp_path / "runtime.yaml"
    runtime_yaml.write_text("runtime: {}\n", encoding="utf-8")
    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: pbench_baseline_harness\n"
        "agent_model: gpt-6-luna\n",
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match="agent_model must be a mapping"):
        load_experiment_config(config_yaml)


def test_initialize_session_uses_map_transition_and_pbench_bootstrap(
    tmp_path, monkeypatch
):
    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text(
        "map_id: workshop/test\nsource_map_id: pbench/workshop/source\n",
        encoding="utf-8",
    )
    config = experiment_config(tmp_path)
    config = ExperimentConfig(
        runtime_config=config.runtime_config,
        environment=EnvironmentConfig(
            map_yaml=map_yaml,
        ),
        agent=config.agent,
        run=config.run,
    )
    calls = []

    class RecordingLifecycle:
        def __init__(self, record):
            self.record = record

        def prepare_initial_session(self, console, **kwargs):
            calls.append(("prepare", console, kwargs))
            self.record.apply_event(
                {
                    "event_type": "seen",
                    "seen_entity": "initial-cube",
                    "life_time": 0.0,
                }
            )

    class Environment:
        console = type(
            "Console",
            (),
            {"poll_raw_text": lambda self: "", "poll_events": lambda self: [],
             "command": lambda self, *_args, **_kwargs: ""},
        )()

        def setpause(self):
            pass

        def capture_rgb(self):
            return np.zeros((2, 3, 3), dtype=np.uint8)

    env = Environment()
    adapter = PortalBenchEnv(
        env,
        config.environment,
        action_executor=None,
        lifecycle_factory=RecordingLifecycle,
    )
    record = adapter.prepare(python_time_limit_seconds=600.0)

    assert record.map_id == "workshop/test"
    assert calls[0][0] == "prepare"
    assert calls[0][2]["source_map_id"] == "pbench/workshop/source"
    assert calls[0][2]["time_limit_seconds"] is None
    observation = adapter.observe(
        agent_step=0,
        env_step=0,
        elapsed_seconds=0.0,
        remaining_seconds=600.0,
        game_time_seconds=0.0,
    )
    assert observation.new_events[0]["seen_entity"] == "initial-cube"
    assert observation.seen_objects == ("initial-cube",)


def test_counted_agent_time_can_expire_budget_before_execution(
    tmp_path,
):
    controller = FakeGameController()
    env = FakeBaselineEnv(controller)
    config = experiment_config(tmp_path)
    config = ExperimentConfig(
        runtime_config=config.runtime_config,
        environment=config.environment,
        agent=config.agent,
        run=RunLoopConfig(
            time_limit_seconds=5.0,
            count_agent_time=True,
            output_dir=tmp_path,
        ),
    )

    class Clock:
        now = 0.0

        def __call__(self):
            return self.now

    clock = Clock()

    def slow_agent(_obs):
        clock.now += 6.0
        return Action("turn", {"direction": "right", "degrees": 10})

    summary = run_experiment(
        env,
        config,
        agent=slow_agent,
        monotonic=clock,
        agent_env_factory=FakeAgentEnv,
    )

    assert summary["timed_out"] is True
    assert summary["agent_step"] == 1
    assert summary["env_step"] == 0
    assert summary["elapsed_seconds"] == 5.0
    assert controller.calls == []


def test_agent_environment_controls_observation_fields_and_uses_python_time(
    tmp_path,
):
    class Console:
        def command(self, _command, **_kwargs):
            return ""

        def poll_raw_text(self):
            return "private console text"

        def poll_events(self):
            return [
                {
                    "event_type": "seen",
                    "seen_entity": "cube-1",
                    "life_time": 99.0,
                },
                {
                    "event_type": "predicate",
                    "predicate_name": "IsHeld",
                    "life_time": 99.0,
                },
            ]

    env = FakeBaselineEnv(FakeGameController())
    env.console = Console()
    config = EnvironmentConfig(
        map_yaml=tmp_path / "map.yaml",
        observation=ObservationConfig(
            console=False,
            event_feedback=False,
            seen=True,
            predicates=True,
            progress=False,
        ),
    )
    adapter = PortalBenchEnv(env, config, ActionExecutor(env.controller))
    adapter.record = BenchmarkRecord(map_id="test/map", map_spec={"progress": []})
    adapter.record.apply_event({"event_type": "seen", "seen_entity": "previous-life-cube"})
    adapter.record.apply_event({"event_type": "player_death", "life_time": 1.0})
    adapter.lifecycle = FakeLifecycle()
    clock = {"now": 12.0}
    adapter.configure_time_sources(
        wall_elapsed=lambda: clock["now"],
        agent_time=lambda: 4.0,
        environment_overhead=lambda _seconds: None,
        monotonic=lambda: clock["now"],
    )
    clock["now"] = 15.0

    obs = adapter.observe(
        agent_step=1,
        env_step=1,
        elapsed_seconds=3.0,
        remaining_seconds=597.0,
        game_time_seconds=99.0,
    )

    assert obs.console_delta == ""
    assert obs.new_events == ()
    assert obs.seen_objects == ("previous-life-cube", "cube-1")
    assert obs.predicate_history[0]["life_time"] == 99.0
    assert obs.predicate_history[0]["game_time"] == 100.0
    assert obs.predicate_history[0]["wall_elapsed_at_receive"] == 15.0
    assert obs.predicate_history[0]["agent_time_before_event"] == 4.0
    assert "vscript_life_time" not in obs.predicate_history[0]
    assert obs.progress_history == ()


def test_action_duration_is_clamped_to_remaining_budget():
    controller = FakeGameController()

    result = ActionDispatch(controller).execute(
        {
            "name": "move_towards_for_duration",
            "arguments": {"point": [0.0, 0.0, 0.0], "duration_s": 1000.0},
        },
        remaining_seconds=2.5,
    )

    assert result.rejected
    assert controller.calls == []


@pytest.mark.parametrize("remaining,requested,elapsed,ok", [
    (None, 10, 10, True), (2.5, 10, 2.5, False), (2.5, 1, 1, True),
    (0, 10, 0, False),
])
def test_wait_dispatch_respects_remaining_budget(monkeypatch, remaining, requested, elapsed, ok):
    import time
    from pbench.control import GameController
    from pbench.control.common.execution_context import current_execution

    # The real controller owns deadline-aware sleep. A recording-only fake
    # cannot test a deadline and need not receive a pre-clamped argument.
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", lambda seconds: setattr(clock, "now", clock.now + seconds))
    controller = GameController(None, None, ensure_vscript=False)
    result = ActionDispatch(controller).execute(
        {"name": "wait", "arguments": {"seconds": requested}}, remaining_seconds=remaining,
    )
    assert result.ok is ok
    assert clock.now == pytest.approx(elapsed)
    assert current_execution() is None
    if not ok:
        assert "budget exhausted" in result.reason


@pytest.mark.parametrize("seconds", [True, "1", -1, float("inf"), float("nan")])
def test_wait_preflight_rejects_invalid_seconds_before_budget_clamping(seconds):
    controller = FakeGameController()
    executor = ActionExecutor(controller)
    action = {"name": "wait", "arguments": {"seconds": seconds}}
    with pytest.raises((TypeError, ValueError)):
        executor.validate(action)
    assert not executor.execute(action, remaining_seconds=1).ok
    assert controller.calls == []


def test_final_progress_after_budget_is_timeout(tmp_path):
    class LateCompletionEnvironment(FakeAgentEnv):
        def __init__(self, env, config, executor):
            super().__init__(env, config, executor)
            self.game_time = 0.0

        def game_time_seconds(self, *, refresh=True):
            return self.game_time

        def completion_budget_seconds(self, *, count_agent_time):
            return self.game_time

        def step(self, action, *, remaining_seconds=None, resolved=None):
            result = self.executor.execute(
                action,
                remaining_seconds=remaining_seconds,
            )
            self.game_time = 6.0
            self.completed = True
            return result

        def finish(self, elapsed_seconds, output_path):
            self.record.end_current_life(self.game_time, append_next=False)
            self.record.save_json(output_path)
            return output_path

    config = experiment_config(tmp_path)
    config = ExperimentConfig(
        runtime_config=config.runtime_config,
        environment=config.environment,
        agent=config.agent,
        run=RunLoopConfig(time_limit_seconds=5.0, output_dir=tmp_path),
    )
    summary = run_experiment(
        FakeBaselineEnv(FakeGameController()),
        config,
        agent=lambda _obs: Action(
            "turn", {"direction": "right", "degrees": 10}
        ),
        agent_env_factory=LateCompletionEnvironment,
    )

    assert summary["completed"] is False
    assert summary["timed_out"] is True
    assert summary["status"] == "time_limit"
    assert summary["game_time_seconds"] == 6.0


def test_agent_exception_persists_terminal_run(tmp_path):
    def broken_agent(_observation):
        raise TimeoutError("model request timed out")

    with pytest.raises(TimeoutError, match="model request timed out"):
        run_experiment(
            FakeBaselineEnv(FakeGameController()),
            experiment_config(tmp_path),
            agent=broken_agent,
            agent_env_factory=FakeAgentEnv,
        )

    run_dirs = [path for path in tmp_path.iterdir() if path.is_dir()]
    assert len(run_dirs) == 1
    session_path = run_dirs[0] / "events.json"
    log_path = run_dirs[0] / "decisions.jsonl"
    assert session_path.is_file()
    records = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    assert records[-1]["type"] == "run_end"
    assert records[-1]["status"] == "agent_error"
    assert records[-1]["error"]["phase"] == "infer_action"


def test_prepare_exception_preserves_original_error_and_run_end(tmp_path):
    class BrokenEnvironment(FakeAgentEnv):
        def prepare(self, *, python_time_limit_seconds, run_id=None):
            raise ValueError("invalid map specification")

    with pytest.raises(ValueError, match="invalid map specification"):
        run_experiment(
            FakeBaselineEnv(FakeGameController()),
            experiment_config(tmp_path),
            agent=lambda _obs: None,
            agent_env_factory=BrokenEnvironment,
        )

    run_dirs = [path for path in tmp_path.iterdir() if path.is_dir()]
    assert len(run_dirs) == 1
    records = [
        json.loads(line)
        for line in (run_dirs[0] / "decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert records[-1]["status"] == "environment_error"
    assert records[-1]["error"]["message"] == "invalid map specification"


def test_max_actions_per_decision_is_configurable(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: pbench_baseline_harness\n"
        "agent_output:\n"
        "  max_actions_per_decision: 5\n",
        encoding="utf-8",
    )

    config = load_experiment_config(config_yaml)
    assert config.run.max_actions_per_decision == 5

    agent = create_agent(AgentConfig(
        method="pbench_baseline_harness", settings={"max_actions_per_decision": 5}))
    assert agent.max_actions_per_decision == 5
    assert "1-5 items" in agent.system_prompt
    assert "Actions execute in list order" in agent.system_prompt

    (tmp_path / "bad.yaml").write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: pbench_baseline_harness\n"
        "agent_output:\n"
        "  max_actions_per_decision: 0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="max_actions_per_decision"):
        load_experiment_config(tmp_path / "bad.yaml")


def _read_run_records(tmp_path):
    run_dirs = [path for path in tmp_path.iterdir() if path.is_dir()]
    assert len(run_dirs) == 1
    return [
        json.loads(line)
        for line in (run_dirs[0] / "decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]


def test_keyboard_interrupt_persists_interrupted_run_end(tmp_path):
    def interrupted_agent(_observation):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_experiment(
            FakeBaselineEnv(FakeGameController()),
            experiment_config(tmp_path),
            agent=interrupted_agent,
            agent_env_factory=FakeAgentEnv,
        )

    records = _read_run_records(tmp_path)
    assert records[-1]["type"] == "run_end"
    assert records[-1]["status"] == "interrupted"
    assert records[-1]["error"]["type"] == "KeyboardInterrupt"


def test_post_decision_bookkeeping_failure_is_internal_error(
    tmp_path, monkeypatch
):
    def broken_bookkeeping(self, result):
        raise RuntimeError("disk full while persisting memory")

    monkeypatch.setattr(ExpRunner, "_record_harness_result", broken_bookkeeping)

    with pytest.raises(RuntimeError, match="disk full"):
        run_experiment(
            FakeBaselineEnv(FakeGameController()),
            experiment_config(tmp_path),
            agent=lambda _obs: Action(
                "turn", {"direction": "right", "degrees": 10}
            ),
            agent_env_factory=FakeAgentEnv,
        )

    records = _read_run_records(tmp_path)
    assert records[-1]["status"] == "internal_error"
    assert records[-1]["error"]["phase"] == "record_decision"


def test_fail_never_masks_original_when_persistence_is_broken(
    tmp_path, monkeypatch
):
    class BrokenPrepareEnvironment(FakeAgentEnv):
        def prepare(self, *, python_time_limit_seconds, run_id=None):
            raise ValueError("invalid map specification")

    def broken_finish(self, *, status=None):
        raise RuntimeError("ExpRunner has not started")

    monkeypatch.setattr(ExpRunner, "finish", broken_finish)

    with pytest.raises(ValueError, match="invalid map specification"):
        run_experiment(
            FakeBaselineEnv(FakeGameController()),
            experiment_config(tmp_path),
            agent=lambda _obs: None,
            agent_env_factory=BrokenPrepareEnvironment,
        )


@pytest.mark.parametrize("failed_record", ["run_start", "run_end"])
def test_log_failure_reaches_batch_policy_without_claiming_durable_summary(tmp_path, monkeypatch, failed_record):
    from pbench.experiments.recorder import RunRecorder
    from pbench.experiments.supervision import dispatch_stop_reason
    original_write = RunRecorder.write

    def write(recorder, record):
        if record["type"] == failed_record:
            raise OSError("log disk full")
        return original_write(recorder, record)

    monkeypatch.setattr(RunRecorder, "write", write)
    with pytest.raises(OSError, match="log disk full") as caught:
        run_experiment(FakeBaselineEnv(FakeGameController()), experiment_config(tmp_path),
                       agent=lambda obs: Action("turn", {"direction": "right", "degrees": 1}),
                       agent_env_factory=FakeAgentEnv)
    exc = caught.value
    assert "log disk full" in exc.pbench_persistence_error
    assert dispatch_stop_reason({"persistence_error": exc.pbench_persistence_error})
    if failed_record == "run_end":
        assert not hasattr(exc, "pbench_run_summary")
        assert _read_run_records(tmp_path)[-1]["type"] != "run_end"
    else:
        assert exc.pbench_run_summary["persistence_error"]


@pytest.mark.parametrize("disk_failed", [False, True])
def test_game_failure_during_finalization_is_local_unless_record_save_fails(tmp_path, monkeypatch, disk_failed):
    from pbench.experiments.supervision import dispatch_stop_reason

    class DeadGame(FakeAgentEnv):
        def step(self, *args, **kwargs):
            raise ConnectionError("game died during action")

        def finish(self, *args):
            raise ConnectionError("game console is closed")

    if disk_failed:
        def fail_save(*args):
            raise OSError("disk full")
        monkeypatch.setattr(BenchmarkRecord, 'save_json', fail_save)
    with pytest.raises(ConnectionError, match="game died during action") as caught:
        run_experiment(FakeBaselineEnv(FakeGameController()), experiment_config(tmp_path),
                       agent=lambda obs: Action("turn", {"direction": "right", "degrees": 1}),
                       agent_env_factory=DeadGame)
    summary = caught.value.pbench_run_summary
    assert summary['status'] == 'environment_error'
    assert summary['finalization_error'] == 'ConnectionError: game console is closed'
    assert bool(summary['persistence_error']) == disk_failed
    assert bool(dispatch_stop_reason(summary)) == disk_failed


def test_unloaded_map_with_no_record_does_not_become_batch_persistence_failure(tmp_path):
    from pbench.experiments.supervision import dispatch_stop_reason

    class UnloadedMap(FakeAgentEnv):
        def prepare(self, **kwargs):
            self.record = None
            raise FileNotFoundError("map BSP unavailable")

        def finish(self, *args):
            raise RuntimeError("environment never prepared")

    with pytest.raises(FileNotFoundError, match="map BSP unavailable") as caught:
        run_experiment(FakeBaselineEnv(FakeGameController()), experiment_config(tmp_path),
                       agent=lambda obs: None, agent_env_factory=UnloadedMap)
    summary = caught.value.pbench_run_summary
    assert summary['status'] == 'environment_error'
    assert summary['persistence_error'] is None
    assert summary['finalization_error']
    assert dispatch_stop_reason(summary) is None


def test_experiment_config_rejects_unknown_method(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: nativ\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError, match="unknown agent method 'nativ'"
    ):
        load_experiment_config(config_yaml)


def test_experiment_config_rejects_method_path_traversal(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n"
        "  map_yaml: map.yaml\n"
        "agent:\n"
        "  method: ../native\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="plain directory name"):
        load_experiment_config(config_yaml)


def test_model_call_limit_stops_run(tmp_path):
    from pbench.harnesses.common.trace import emit_model_trace

    remaining_calls = []

    def counting_agent(_observation):
        remaining_calls.append(_observation.remaining_interactions)
        # A failed transport attempt and its successful retry consume one return.
        emit_model_trace({"type": "model_request"})
        emit_model_trace({"type": "model_error", "error_type": "APITimeoutError"})
        emit_model_trace({"type": "model_request"})
        emit_model_trace({"type": "model_response"})
        return Action("turn", {"direction": "right", "degrees": 10})

    class OpenEndedEnvironment(FakeAgentEnv):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            return self.executor.execute(
                action, remaining_seconds=remaining_seconds
            )

    base = experiment_config(tmp_path)
    config = ExperimentConfig(
        runtime_config=base.runtime_config,
        environment=base.environment,
        agent=base.agent,
        run=RunLoopConfig(
            time_limit_seconds=600.0, output_dir=tmp_path, max_model_calls=2
        ),
    )

    summary = run_experiment(
        FakeBaselineEnv(FakeGameController()),
        config,
        agent=counting_agent,
        agent_env_factory=OpenEndedEnvironment,
    )

    assert summary["status"] == "model_call_limit"
    assert summary["agent_step"] == 2
    assert summary["model_call_count"] == 2
    assert remaining_calls == [300, 299]
    records = _read_run_records(tmp_path)
    assert records[0]["type"] == "run_start"
    assert records[0]["max_model_calls"] == 2
    assert records[-1]["model_call_count"] == 2


def test_experiment_config_parses_and_validates_max_model_calls(tmp_path):
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n  map_yaml: map.yaml\n"
        "agent:\n  method: pbench_baseline_harness\n"
        "run:\n  max_model_calls: 300\n",
        encoding="utf-8",
    )

    assert load_experiment_config(config_yaml).run.max_model_calls == 300

    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n  map_yaml: map.yaml\n"
        "agent:\n  method: pbench_baseline_harness\n"
        "run:\n  max_model_calls: 0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="max_model_calls"):
        load_experiment_config(config_yaml)


def test_native_harness_alias_is_rejected():
    from pbench.harnesses.registry import harness_module
    with pytest.raises(ValueError, match="unknown harness: native"):
        harness_module("native")
