from pathlib import Path
from types import SimpleNamespace

import pytest

from pbench.env.benchmark.actions import Action
from pbench.control.actions import ActionExecutor, get_action_catalog
from pbench.control import (
    GameController, InputSegment, InputSequence, TimedInputExecutor,
)
from pbench.env.input import KeyboardMouseController
from pbench.env.window import PortalWindowController
from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.record import BenchmarkRecord


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, duration):
        self.now += duration


class Backend:
    window_handle = 1

    def __init__(self, clock):
        self.clock = clock
        self.keys = set()
        self.buttons = set()
        self.events = []
        self.mouse_error = None

    def key_down(self, key):
        self.keys.add(key)
        self.events.append((self.clock(), "down", key))

    def key_up(self, key):
        if key in self.keys:
            self.keys.remove(key)
            self.events.append((self.clock(), "up", key))

    def mouse_down(self, button):
        self.buttons.add(button)
        self.events.append((self.clock(), "button_down", button))

    def mouse_up(self, button):
        if button in self.buttons:
            self.buttons.remove(button)
            self.events.append((self.clock(), "button_up", button))

    def move_mouse(self, dx, dy):
        if self.mouse_error:
            raise self.mouse_error
        self.events.append((self.clock(), "mouse", dx, dy))


def setup_control():
    clock = Clock()
    backend = Backend(clock)
    window = PortalWindowController(backend=backend, dbg=False)
    high = GameController(window, object(), ensure_vscript=False)
    low = TimedInputExecutor(window.input, monotonic=clock, sleep=clock.sleep)
    return clock, backend, high, low


@pytest.mark.parametrize("payload", [
    {}, {"segments": []}, {"segments": "wrong"},
    {"segments": [{"seconds": True}]},
    {"segments": [{"seconds": float("nan")}]},
    {"segments": [{"seconds": float("inf")}]},
    {"segments": [{"seconds": 10 ** 1000}]},
    {"segments": [{"seconds": -1}]},
    {"segments": [{"seconds": 0}]},
    {"segments": [{"seconds": 31}]},
    {"segments": [{"seconds": 11}]},
    {"segments": [{"seconds": 5}, {"seconds": 6}]},
    {"segments": [{"seconds": 0.01}] * 1001},
    {"segments": [{"seconds": 1, "keys": ["escape"]}]},
    {"segments": [{"seconds": 1, "keys": ["w", "w"]}]},
    {"segments": [{"seconds": 1, "buttons": [1]}]},
    {"segments": [{"seconds": 1, "buttons": ["middle"]}]},
    {"segments": [{"seconds": 1, "mouse_delta": [True, 1]}]},
    {"segments": [{"seconds": 1, "mouse_delta": [0.5, 1]}]},
    {"segments": [{"seconds": 1, "mouse_delta": [32768, 0]}]},
    {"segments": [{"seconds": 1, "mouse": {"mode": "linear"}}]},
    {"segments": [{"seconds": 1}], "extra": True},
])
def test_invalid_sequence_never_sends_input(payload):
    _, backend, _, low = setup_control()
    with pytest.raises((TypeError, ValueError)):
        low.execute(payload)
    assert backend.events == []


def test_direct_dataclasses_validate_and_freeze_arrays():
    keys = ["w"]
    segment = InputSegment(0.5, keys=keys)
    keys.append("space")
    assert segment.keys == ("w",)
    with pytest.raises(ValueError):
        InputSequence([InputSegment(20), InputSegment(20)])


def test_shared_inputs_and_segment_start_mouse_with_wait():
    _, backend, high, low = setup_control()
    assert high.input_controller is low.input is high.window_controller.input
    assert isinstance(low.input, KeyboardMouseController)
    result = low.execute({"segments": [
        {"seconds": 0.5, "keys": ["w"]},
        {"seconds": 0.3, "keys": ["w"], "mouse_delta": [80, -10]},
        {"seconds": 0.1, "keys": ["w", "space"], "buttons": ["right"]},
        {"seconds": 0.5},
    ]})
    assert result.ok and result.completed_segments == 4
    assert result.elapsed_seconds == pytest.approx(1.4)
    assert [(e[1:]) for e in backend.events] == [
        ("down", "w"), ("mouse", 80, -10), ("down", "space"),
        ("button_down", 3), ("up", "space"), ("up", "w"), ("button_up", 3),
    ]
    assert backend.events[1][0] == pytest.approx(0.5)
    assert not backend.keys and not backend.buttons


def test_budget_interrupts_inside_segment():
    _, backend, _, low = setup_control()
    result = low.execute({"segments": [
        {"seconds": 0.2, "keys": ["w"]},
        {"seconds": 2, "keys": ["w", "space"], "buttons": ["left"]},
    ]}, remaining_seconds=0.35)
    assert result.aborted and not result.ok
    assert result.completed_segments == 1
    assert result.elapsed_seconds == pytest.approx(0.35)
    assert "budget" in result.reason
    assert not backend.keys and not backend.buttons


@pytest.mark.parametrize("error", [RuntimeError("injection failed"), KeyboardInterrupt()])
def test_failure_and_cancellation_release_all_inputs(error):
    _, backend, _, low = setup_control()
    backend.mouse_error = error
    sequence = {"segments": [{
        "seconds": 0.2, "keys": ["w"], "buttons": ["left"], "mouse_delta": [1, 0],
    }]}
    if isinstance(error, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            low.execute(sequence)
    else:
        result = low.execute(sequence)
        assert not result.ok and "injection failed" in result.reason
    assert not backend.keys and not backend.buttons


def test_late_schedule_aborts_without_compressing_next_segment():
    clock, backend, _, low = setup_control()
    low.sleep = lambda seconds: clock.sleep(seconds + 0.2)
    result = low.execute({"segments": [
        {"seconds": 0.1, "keys": ["w"]},
        {"seconds": 0.01, "keys": ["space"]},
    ]})
    assert result.aborted and "overrun" in result.reason
    assert not any(event[1:] == ("down", "space") for event in backend.events)
    assert not backend.keys


def test_small_dispatch_overhead_uses_cumulative_deadlines():
    clock, backend, _, low = setup_control()
    move = backend.move_mouse

    def delayed_move(dx, dy):
        move(dx, dy)
        clock.sleep(0.005)

    backend.move_mouse = delayed_move
    result = low.execute({"segments": [
        {"seconds": 0.1, "mouse_delta": [1, 0]} for _ in range(10)
    ]})
    assert result.ok
    assert result.elapsed_seconds == pytest.approx(1.0)


def test_catalog_and_dispatch_share_one_authority():
    _, _, high, low = setup_control()
    executor = ActionExecutor(high, low)
    actions = [Action("turn", {"direction": "left", "degrees": 1}),
               Action("drop_turret_from_height", {})]
    agent_names = {entry["name"] for entry in get_action_catalog()}
    tooling_names = {entry["name"] for entry in get_action_catalog(include_grounded=True)}
    # The atomic agent catalog admits turn; the trimmed v48 composite
    # catalog adds tooling-only entries like throw, and no longer contains
    # the removed raw-input action.
    assert "turn" in agent_names
    assert "drop_turret_from_height" not in agent_names
    assert {"turn", "drop_turret_from_height"} <= tooling_names
    assert "execute_input_sequence" not in tooling_names
    assert executor.validate(actions[0]) == actions[0]
    assert executor.validate(actions[1]) == actions[1]


def make_environment(event_type=None):
    clock, backend, high, low = setup_control()
    delivered = False

    def events():
        nonlocal delivered
        if event_type and clock() >= 0.1 and not delivered:
            delivered = True
            if event_type == "progress":
                return [{"event_type": "progress", "progress_id": "exit", "life_time": clock()}]
            return [{"event_type": event_type, "life_time": clock()}]
        return []

    calls = []
    runtime = SimpleNamespace(
        resume=lambda: calls.append("resume"), setpause=lambda: calls.append("pause"),
        console=SimpleNamespace(poll_raw_text=lambda: "", poll_events=events),
    )
    env = PortalBenchEnv(runtime, PortalBenchEnvConfig(Path("unused")),
                         ActionExecutor(high, low))
    env.record = BenchmarkRecord(map_id="test")
    env.record.map_spec = {"progress": [{"id": "exit"}]}
    env.lifecycle = object()
    env._monotonic = clock

    def fake_restore():
        calls.append("restore")
        # Mirror the real restore's hard release for the wiring under test.
        env.action_executor.release_all_inputs()

    env._restore_after_death = fake_restore
    return env, backend, high, calls


def test_preflight_rejects_before_resume_and_before_releasing_held_input():
    env, backend, high, calls = make_environment()
    high.crouch()
    result = env.step(Action("move_for_duration", {"keys": ["w"], "seconds": -1}))
    assert not result.ok and calls == []
    assert backend.keys == {"ctrl"}
    assert high._crouch_mode_active


@pytest.mark.parametrize("event_type,reason", [
    ("player_death", "player died"), ("mapspawn_ready", "map changed"),
    ("progress", "task completed"),
])
def test_environment_stops_sequence_then_recovers(event_type, reason):
    env, backend, high, calls = make_environment(event_type)
    high.crouch()
    result = env.step(Action("move_for_duration", {"keys": ["w"], "seconds": 2}),
                      remaining_seconds=5)
    assert not result.ok and result.reason == reason
    assert not backend.buttons
    if event_type == "player_death":
        assert result.requires_observation
        # Death reaches the hard lifecycle release: everything drops.
        assert not backend.keys
        assert not high._crouch_mode_active
    else:
        # Persistent crouch survives the per-action release.
        assert backend.keys == {"ctrl"}
        assert high._crouch_mode_active
    assert calls[:2] == ["resume", "pause"]
    assert ("restore" in calls) == (event_type == "player_death")


def test_action_roundtrip_and_public_controller_import():
    from pbench.control import GameController as Current
    action = Action("move_forward", {"seconds": 1})
    assert Action.from_value(action) == action
    assert Current is GameController


def test_callback_cannot_extend_budget_before_input_dispatch():
    clock, backend, _, low = setup_control()
    result = low.execute({"segments": [{"seconds": 1, "keys": ["w"]}]},
                         remaining_seconds=0.01,
                         should_abort=lambda: clock.sleep(0.02))
    assert result.aborted and "budget" in result.reason
    assert backend.events == []


def test_environment_pauses_even_when_input_release_fails():
    env, _, high, calls = make_environment()

    def fail_release():
        raise RuntimeError("cannot release")

    high.release_inputs = fail_release
    with pytest.raises(RuntimeError, match="cannot release"):
        env.step(Action("move_for_duration", {"keys": ["w"], "seconds": 0.1}))
    assert calls == ["resume", "pause"]


@pytest.mark.parametrize("pause_fails", [False, True])
def test_environment_pauses_before_releasing_inputs(monkeypatch, pause_fails):
    env, _, _, calls = make_environment()

    def pause():
        calls.append("pause")
        if pause_fails:
            raise RuntimeError("cannot pause")

    monkeypatch.setattr(env.runtime, "setpause", pause)
    monkeypatch.setattr(env.action_executor, "execute", lambda *args, **kwargs: calls.append("action"))
    monkeypatch.setattr(env.action_executor, "release_inputs", lambda: calls.append("release"))
    action = Action("move_for_duration", {"keys": ["w"], "seconds": 0.1})
    if pause_fails:
        with pytest.raises(RuntimeError, match="cannot pause"):
            env.step(action)
    else:
        env.step(action)
    assert calls == ["resume", "action", "pause", "release"]


def test_cleanup_attempts_remaining_inputs_after_one_release_error():
    _, backend, _, low = setup_control()
    backend.key_down("w")
    backend.key_down("space")
    backend.mouse_down(1)
    release = backend.key_up

    def fail_w(key):
        if key == "w":
            raise RuntimeError("key failure")
        release(key)

    backend.key_up = fail_w
    with pytest.raises(RuntimeError, match="key failure"):
        low.input.release_all()
    assert backend.keys == {"w"}
    assert not backend.buttons


def test_native_agent_catalog_excludes_raw_input_batches():
    from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent

    agent = NativeAgent()
    action, error = agent._parse_decision({"observation": "", "reasoning": "", "actions": [{
        "name": "turn", "arguments": {"direction": "left", "degrees": 1},
    }]})
    assert action is not None and not error
    action, error = agent._parse_decision({"observation": "", "reasoning": "", "actions": [{
        "name": "execute_input_sequence", "arguments": {"segments": [{"seconds": 0.1}]},
    }]})
    assert action is None and "unsupported action" in error
    assert "- move_for_duration {keys:" in agent.system_prompt
    assert "- execute_input_sequence {segments:" not in agent.system_prompt


def test_control_mode_key_is_rejected(tmp_path):
    from pbench.experiments.run_config import load_experiment_config

    (tmp_path / "runtime.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("{}", encoding="utf-8")
    config = tmp_path / "experiment.yaml"
    config.write_text(
        "runtime_config: runtime.yaml\nenvironment:\n  map_yaml: map.yaml\n"
        "  control_mode: high_only\nagent:\n  method: pbench_baseline_harness\n", encoding="utf-8",
    )
    with pytest.raises(ValueError, match="control_mode was removed"):
        load_experiment_config(config)
