"""Arrival must distinguish entering a region from stopping inside it."""

import math
from types import SimpleNamespace

import pytest

from pbench.control import ControlConfig, GameController, PlayerPose
from pbench.control.common.conditions import NearPoint


@pytest.fixture
def walker(monkeypatch):
    state = SimpleNamespace(now=0.0, x=0.0, speed=175.0, held=False, releases=[])

    def release():
        state.held = False
        state.releases.append(state.x)

    inputs = SimpleNamespace(
        start_moving_w=lambda: setattr(state, "held", True),
        end_moving_w=release,
    )
    for key in "asd":
        setattr(inputs, f"start_moving_{key}", lambda: None)
        setattr(inputs, f"end_moving_{key}", lambda: None)

    def advance(seconds):
        # A simple physical plant: ordinary-ground acceleration and release
        # friction. Integrate independently of the controller's query cadence.
        while seconds > 1e-9:
            dt = min(seconds, 0.002)
            state.speed = (min(175, state.speed + 1200 * dt) if state.held
                           else state.speed * math.exp(-dt / 0.166))
            if state.speed < 0.5:
                state.speed = 0
            state.x += state.speed * dt
            state.now += dt
            seconds -= dt

    monkeypatch.setattr("time.monotonic", lambda: state.now)
    monkeypatch.setattr("time.sleep", advance)
    core = GameController(inputs, object(), ensure_vscript=False)
    core.read_pose = lambda **kw: PlayerPose(
        (state.x, 0, 0), (0, 0, 0), (state.x, 0, 64), (0, 0, 0),
        {"velocity": (state.speed, 0, 0)},
    )
    return core, state


def test_coarse_arrival_preserves_speed_and_releases_keys(walker):
    core, state = walker
    assert core.move_to((120, 0, 0), terminal_condition=NearPoint((120, 0, 0), 20)).ok
    assert state.speed == 175
    assert not state.held
    assert len(state.releases) == 1


def test_precise_arrival_releases_early_and_confirms_rest(walker):
    core, state = walker
    target = (120, 0, 0)
    region = NearPoint(target, 20)
    assert core.move_to(target, terminal_condition=region, stop_on_arrival=True).ok
    assert state.releases[0] < 100  # release before entering the region
    assert region(core.read_pose())
    assert state.speed <= core.config.move_settle_speed_units_per_s
    assert not state.held


def test_being_in_region_with_speed_is_not_precise_success(walker):
    core, state = walker
    state.x = 120
    assert core.move_to((120, 0, 0), terminal_condition=NearPoint((120, 0, 0), 40),
                        stop_on_arrival=True).ok
    assert state.now > 0.4
    assert state.speed <= 3


def test_unstoppable_motion_cannot_report_settled_success(walker):
    core, state = walker
    core.read_pose = lambda **kw: PlayerPose(
        (120, 0, 0), (0, 0, 0), (120, 0, 64), (0, 0, 0),
        {"velocity": (175, 0, 0)},
    )
    result = core.move_to((120, 0, 0), terminal_condition=NearPoint((120, 0, 0), 20),
                          stop_on_arrival=True, timeout_s=0.5)
    assert not result.ok and "timed out" in result.reason
    assert not state.held


@pytest.mark.parametrize("value", [0, -1, float("nan")])
def test_invalid_drift_config_rejected(walker, value):
    core, _ = walker
    with pytest.raises(ValueError, match="move_release_drift_time_s"):
        core.move_to((120, 0, 0), terminal_condition=NearPoint((120, 0, 0), 20),
                     config=ControlConfig(move_release_drift_time_s=value))


def test_align_pose_can_finish_while_moving(walker):
    core, state = walker
    assert core.align_pose((0, 0, 0), yaw_deg=0, stop_on_arrival=False).ok
    assert state.now == 0 and state.speed == 175
