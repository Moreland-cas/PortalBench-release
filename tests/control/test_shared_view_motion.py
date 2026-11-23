"""Behavioral checks for the common turn rate across closed-loop actions."""

from types import SimpleNamespace

import pytest

from pbench.control import ControlConfig, PlayerPose


@pytest.fixture
def turn_simulation(controller, monkeypatch):
    state = SimpleNamespace(now=0.0, yaw=90.0, pitch=25.0, events=[])
    monkeypatch.setattr("time.monotonic", lambda: state.now)
    monkeypatch.setattr("time.sleep", lambda dt: setattr(state, "now", state.now + dt))

    def read(**kwargs):
        return PlayerPose((0, 0, 0), (state.pitch, state.yaw, 0),
                          (0, 0, 64), (state.pitch, state.yaw, 0), {})

    def mouse(du, dv):
        state.events.append((state.now, du, dv))
        cfg = state.cfg
        state.yaw += du * cfg.mouse_degrees_per_unit / cfg.yaw_mouse_sign
        state.pitch += dv * cfg.mouse_degrees_per_unit / cfg.pitch_mouse_sign

    monkeypatch.setattr(controller, "read_pose", read)
    monkeypatch.setattr(controller.input_controller, "move_mouse", mouse)
    return state


@pytest.mark.parametrize("budget", [12.0, 32.0])
@pytest.mark.parametrize("mouse_cap", [60, 180])
def test_walk_turn_matches_aim_commands_and_timing(
        controller, turn_simulation, budget, mouse_cap):
    state = turn_simulation
    state.cfg = ControlConfig(view_max_step_deg=budget,
                              max_mouse_units_per_tick=mouse_cap)

    def run(action):
        state.now, state.yaw, state.pitch = 0.0, 90.0, 25.0
        state.events.clear()
        if action == "aim":
            result = controller._aim_angles(0, None, config=state.cfg)
        else:
            result = controller.move_to(
                (1000, 0, 0), config=state.cfg,
                terminal_condition=lambda pose: abs(pose.eye_angles[1]) <= 2)
        assert result.ok
        assert state.pitch == 25.0
        return list(state.events), state.now

    aim_events, aim_duration = run("aim")
    walk_events, walk_duration = run("walk")
    assert walk_events == aim_events
    assert walk_duration == pytest.approx(aim_duration)
    assert all(abs(du) <= mouse_cap and dv == 0 for _, du, dv in walk_events)


def test_walk_abort_interrupts_turn_batch_between_ticks(controller, turn_simulation):
    state = turn_simulation
    state.cfg = ControlConfig()
    result = controller.move_to(
        (1000, 0, 0), config=state.cfg,
        terminal_condition=lambda _: False,
        should_abort=lambda: "player died" if state.events else None)
    assert not result.ok and result.reason == "player died"
    assert len(state.events) == 1
    assert state.now == pytest.approx(1 / state.cfg.tick_hz)


def test_walk_timeout_bounds_turn_batch(controller, turn_simulation):
    state = turn_simulation
    state.cfg = ControlConfig()
    result = controller.move_to(
        (1000, 0, 0), config=state.cfg, timeout_s=.05,
        terminal_condition=lambda _: False)
    assert not result.ok and "timed out" in result.reason
    assert len(state.events) == 2
    assert state.now == pytest.approx(.05)


@pytest.mark.parametrize("budget", [12.0, 32.0])
def test_pose_alignment_uses_same_turn_rate_without_slow_io_catchup(
        controller, turn_simulation, monkeypatch, budget):
    state = turn_simulation
    state.cfg = ControlConfig(view_max_step_deg=budget, move_tap_interval=0)
    # Keep the error large, and end by an explicit abort after four ticks.
    # Slow queries must not grant a larger angular budget on later samples.
    read = controller.read_pose

    def slow_read(**kwargs):
        state.now += .2
        return read(**kwargs)

    monkeypatch.setattr(controller, "read_pose", slow_read)
    result = controller.align_pose(
        (0, 0, 0), yaw_deg=0, pitch_deg=25, config=state.cfg,
        should_abort=lambda: "done" if len(state.events) == 4 else None)
    assert not result.ok and result.reason == "done"
    coarse_ticks = round(state.cfg.tick_hz * state.cfg.view_query_interval_s)
    expected_units = round(budget / coarse_ticks / state.cfg.mouse_degrees_per_unit)
    assert [du for _, du, _ in state.events] == [expected_units] * 4
    assert all(dv == 0 for _, _, dv in state.events)
    assert all(b[0] - a[0] >= .2 for a, b in zip(state.events, state.events[1:]))
