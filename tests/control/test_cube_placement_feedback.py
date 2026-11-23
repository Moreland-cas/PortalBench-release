from dataclasses import replace
from types import SimpleNamespace
import math

import pytest

from pbench.control import ControlConfig, ControlResult, EntityRef
from pbench.control.grounded_control import placement


def box(center, half):
    return tuple(tuple(center[i] + sign[i] * half[i] for i in range(3))
                 for sign in ((x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)))


def rig(monkeypatch, center=(24., 20., 28.), yaw=0., stuck=False):
    clock = [0.]
    monkeypatch.setattr(placement.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(placement.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    cube, button = EntityRef(entity_index=1), EntityRef(entity_index=2)
    position = list(center)
    pulses = []

    def tap(keys, *, duration_s):
        pulses.append(next(iter(keys)))
        if stuck:
            return
        angle = math.radians(yaw)
        axes = {"w": (math.cos(angle), math.sin(angle)),
                "s": (-math.cos(angle), -math.sin(angle)),
                "d": (math.sin(angle), -math.cos(angle)),
                "a": (-math.sin(angle), math.cos(angle))}
        axis = axes[next(iter(keys))]
        for i in (0, 1):
            position[i] += axis[i] * duration_s * 175.

    control = SimpleNamespace(
        get_held_entity=lambda: (cube, "prop_weighted_cube"),
        get_center=lambda name, index: tuple(position) if index == cube.entity_index else (0, 0, 4),
        read_pose=lambda: SimpleNamespace(origin=(-70, 0, 0), eye_angles=(30, yaw, 0)),
        _tap_movement_keys=tap,
    )
    config = replace(ControlConfig(), move_approach_timeout_s=3., move_no_progress_timeout_s=.4)
    return control, cube, button, config, position, pulses, clock


@pytest.mark.parametrize("yaw", [0., 90., 180., -90.])
def test_cube_error_converges_with_body_relative_forward_and_strafe(monkeypatch, yaw):
    control, cube, button, cfg, position, pulses, _ = rig(monkeypatch, yaw=yaw)
    result = placement._align_held_cube(control, cube, button, cfg)
    assert result.ok
    assert math.hypot(*position[:2]) <= cfg.placement_xy_tolerance
    assert len(set(pulses)) >= 2


@pytest.mark.parametrize("height", [28., 64., 200.])
def test_cube_projection_centered_returns_immediately_at_any_height(monkeypatch, height):
    control, cube, button, cfg, _, pulses, clock = rig(monkeypatch, center=(0, 0, height))
    assert placement._align_held_cube(control, cube, button, cfg).ok
    assert pulses == []
    assert clock[0] == 0.


@pytest.mark.parametrize("error,coarse", [(32., False), (33., True), (140., True)])
def test_cube_distance_selects_coarse_hold_or_fine_tap(monkeypatch, error, coarse):
    control, cube, button, cfg, _, _, _ = rig(monkeypatch, center=(error, 0, 64), stuck=True)
    durations = []
    control._tap_movement_keys = lambda keys, *, duration_s: durations.append(duration_s)
    cfg = replace(cfg, placement_max_adjustments=1)
    assert placement._align_held_cube(control, cube, button, cfg).ok
    assert len(durations) == 1
    if coarse:
        assert cfg.move_tap_duration <= durations[0] <= cfg.placement_coarse_hold_s
    else:
        assert 0.01 <= durations[0] <= cfg.move_tap_duration


@pytest.mark.parametrize("limit", [0, 3, 5])
def test_blocked_cube_still_finishes_after_exact_attempt_budget(monkeypatch, limit):
    control, cube, button, cfg, _, pulses, _ = rig(monkeypatch, stuck=True)
    cfg = replace(cfg, placement_max_adjustments=limit)
    result = placement._align_held_cube(control, cube, button, cfg)
    assert result.ok
    assert len(pulses) == limit
    assert result.final_distance == pytest.approx(math.hypot(24, 20))


def test_missing_center_ends_adjustment_without_blocking_drop(monkeypatch):
    control, cube, button, cfg, _, pulses, _ = rig(monkeypatch)
    control.get_center = lambda *a: None
    assert placement._align_held_cube(control, cube, button, cfg).ok
    assert pulses == []


def test_lost_cube_stops_without_toggling_e(monkeypatch):
    control, cube, button, cfg, _, pulses, _ = rig(monkeypatch)
    control.get_held_entity = lambda: None
    assert not placement._align_held_cube(control, cube, button, cfg).ok
    assert pulses == []


def test_blocked_cube_is_dropped_after_five_corrections(monkeypatch):
    control, cube, button, cfg, _, pulses, clock = rig(monkeypatch, stuck=True)
    released = []
    control.config = cfg
    control._resolve_entity_argument = lambda *a, **k: button
    control._debug = lambda *a: None
    control.level_view = lambda **k: ControlResult(True)
    control._aim_angles = lambda *a, **k: ControlResult(True)
    control.get_held_entity = lambda: None if released else (cube, "prop_weighted_cube")
    control.input_controller = SimpleNamespace(interact=lambda: released.append(clock[0]))
    control._wait_after_instant_action = lambda *a: None
    result = placement.place_cube_on_button(control, button)
    assert result.ok
    assert len(pulses) == 5
    assert len(released) == 1
    assert released[0] >= cfg.placement_pre_drop_delay_s
    assert result.final_distance == pytest.approx(math.hypot(24, 20))
    assert "limit reached" in result.reason


@pytest.mark.parametrize("yaw,expected", [(180, 180), (170, 180), (10, 0), (-170, 180)])
def test_facing_chooses_toward_or_away_with_the_smallest_turn(yaw, expected):
    calls = []
    control = SimpleNamespace(
        read_pose=lambda: SimpleNamespace(origin=(0, 0, 0), eye_angles=(30, yaw, 0)),
        _aim_angles=lambda y, p, **kw: calls.append((y, p)) or ControlResult(True),
    )
    assert placement._face_button_axis(control, (100, 0, 0), ControlConfig()).ok
    assert calls == [(expected, 0.0)]


@pytest.mark.parametrize("released", [True, False])
def test_release_confirmation_polls_without_retrying_e(monkeypatch, released):
    control, cube, _, cfg, _, _, clock = rig(monkeypatch)
    control.get_held_entity = lambda: None if released and clock[0] >= .15 else (cube, "prop_weighted_cube")
    assert placement._wait_for_cube_release(control, cfg) is released
    assert clock[0] <= cfg.placement_release_timeout_s + .05


@pytest.mark.parametrize("align_ok,release_ok", [(False, True), (True, False), (True, True)])
@pytest.mark.parametrize("distance", [70., 96., 120.])
def test_placement_drops_without_bowing_or_turning_after_alignment(monkeypatch, align_ok, release_ok, distance):
    calls = []
    cube, button = EntityRef(entity_index=1), EntityRef(entity_index=2)
    cfg = ControlConfig()

    def stage(name):
        calls.append(name)
        return ControlResult(True, name)

    control = SimpleNamespace(
        config=cfg, _resolve_entity_argument=lambda *a, **k: button,
        get_held_entity=lambda: (cube, "prop_weighted_cube"),
        get_center=lambda *a: (0, 0, 4),
        read_pose=lambda: SimpleNamespace(origin=(distance, 0, 0), eye_angles=(0, 0, 0)),
        move_to=lambda *a, **k: ControlResult(True),
        _debug=lambda *a: None,
        level_view=lambda **k: stage("level"),
        aim_at_entity=lambda *a, **k: pytest.fail("must not bow toward button"),
        aim_at=lambda *a, **k: pytest.fail("must not aim down before release"),
        input_controller=SimpleNamespace(interact=lambda: calls.append("E")),
        _wait_after_instant_action=lambda *a: None,
    )
    monkeypatch.setattr(placement, "_face_button_axis", lambda *a: stage("face"))
    monkeypatch.setattr(placement, "_align_held_cube", lambda *a: ControlResult(align_ok, "alignment"))
    monkeypatch.setattr(placement, "_wait_for_cube_release", lambda *a: release_ok)
    monkeypatch.setattr(placement.time, "sleep", lambda seconds: calls.append(("wait", seconds)))
    result = placement.place_cube_on_button(control, button, aim_height_offset=32)
    assert result.ok is release_ok
    assert calls.count("E") == 1
    assert calls.count("level") == 1
    assert calls.count("face") == int(distance > cfg.placement_face_distance)
    assert calls.count(("wait", 0.1)) == 1
    if result.ok:
        expected = ["level"] + (["face"] if distance > cfg.placement_face_distance else [])
        assert calls == expected + [("wait", 0.1), "E"]
