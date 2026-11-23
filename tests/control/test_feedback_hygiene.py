"""Agent-visible feedback states outcomes without engine geometry.

``execution.detail`` and resolution rejections are built from
controller reason strings and exception text. The hygiene rule under test:
that text may name what happened, but must not echo raw engine payloads
(absolute world coordinates) or engine-measured metric distances -- a
vision-only agent cannot derive those, and supervisor-side channels
(``final_distance``, the GameController debug log) keep the full detail.
"""
from __future__ import annotations

import re

import pytest

from pbench.control import ControlResult, EntityRef, PlayerPose

# Any decimal number is treated as leaked metric geometry in these tests:
# the guarded reasons are written to be fully qualitative.
_METRIC_NUMBER = re.compile(r"\d")


def _pose(origin):
    return PlayerPose(
        origin=tuple(origin),
        angles=(0.0, 0.0, 0.0),
        eye_position=tuple(origin),
        eye_angles=(0.0, 0.0, 0.0),
        raw={},
    )


def _held_cube():
    return (EntityRef(targetname="cube-1", entity_index=7),
            "prop_weighted_cube")


def test_console_json_rejection_does_not_echo_output(controller):
    raw = "AN ERROR HAS OCCURED [the index 'PBench' does not exist]"
    with pytest.raises(RuntimeError) as excinfo:
        controller._extract_json(raw)
    assert str(excinfo.value) == "no JSON object in console output"


def test_player_pose_rejections_stay_stable():
    unavailable = {
        "ok": False, "view_ready": True,
        "origin": [-123.5, 64.0, 12.25],
    }
    with pytest.raises(RuntimeError) as excinfo:
        PlayerPose.from_payload(unavailable)
    assert str(excinfo.value) == "player pose is unavailable"

    incomplete = {
        "ok": True, "view_ready": True,
        "origin": [-123.5, 64.0, 12.25],
    }
    with pytest.raises(RuntimeError) as excinfo:
        PlayerPose.from_payload(incomplete)
    assert str(excinfo.value) == "player pose is incomplete"


def test_ray_cast_rejection_omits_world_payload(controller, fake_console):
    payload = ('{"hit":true,"origin":[-64.5,128.0,0.25],'
               '"direction":[0.0,0.0,1.0],"fraction":0.5}')
    fake_console.responses = [payload]
    with pytest.raises(RuntimeError) as excinfo:
        controller.world_point_from_image_point((0.5, 0.5))
    assert str(excinfo.value) == "ray-cast result is incomplete"
    assert not _METRIC_NUMBER.search(str(excinfo.value))


def test_entity_center_rejection_omits_world_payload(
        controller, fake_console):
    fake_console.responses = ['{"hit":true}']
    with pytest.raises(RuntimeError) as excinfo:
        controller.get_center("button_a", None)
    assert str(excinfo.value) == "entity-center response is incomplete"


def test_portal_transform_rejection_omits_world_origin(
        grounded_controller, fake_console):
    payload = ('{"hit":true,"portal_color":"blue","entity_index":7,'
               '"origin":[100.5,200.0,300.0]}')
    fake_console.responses = [payload]
    with pytest.raises(RuntimeError) as excinfo:
        grounded_controller.get_portal_transform("blue")
    assert str(excinfo.value) == "portal-transform response is incomplete"
    assert not _METRIC_NUMBER.search(str(excinfo.value))


def test_placement_area_reason_carries_no_metric(
        grounded_controller, monkeypatch):
    button = EntityRef(targetname="button_a", entity_index=None)
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", _held_cube)
    monkeypatch.setattr(
        grounded_controller, "get_center", lambda *a, **k: (0.0, 0.0, 0.0))
    monkeypatch.setattr(
        grounded_controller, "level_view", lambda **k: ControlResult(True, "leveled"))
    # Skip coarse movement, then simulate leaving the safe approach area.
    poses = iter([_pose((0.0, 50.0, 0.0)), _pose((0.0, 5000.0, 0.0))])
    monkeypatch.setattr(
        grounded_controller, "read_pose", lambda **k: next(poses))
    monkeypatch.setattr(
        grounded_controller, "aim_at_entity",
        lambda *a, **k: ControlResult(True, "aiming at entity center"))

    result = grounded_controller.place_cube_on_button(
        button,
        min_interact_distance=48.0,
        placement_player_approach_distance_units=96.0,
        aim_height_offset=16.0,
    )

    assert not result.ok
    assert result.reason == "player left the cube placement area"
    assert not _METRIC_NUMBER.search(result.reason)
    # The supervisor side keeps the measurement.
    assert result.final_distance == pytest.approx(5000.0)


def test_portal_too_far_reason_carries_no_metric(
        grounded_controller, monkeypatch):
    entry = {
        "origin": (100.0, 100.0, 64.0),
        "forward": (0.0, 1.0, 0.0),  # wall entry: skips the floor-hull path
        "targetname": "portal_a",
        "entity_index": 11,
    }
    exit_portal = {
        "origin": (900.0, 900.0, 64.0),
        "forward": (0.0, 0.0, 1.0),
        "portal_color": "orange",
        "entity_index": 12,
    }
    monkeypatch.setattr(
        grounded_controller, "move_to",
        lambda *a, **k: ControlResult(True, "reached", 4096.0))
    monkeypatch.setattr(
        grounded_controller, "read_pose",
        lambda **k: _pose((5000.0, 5000.0, 64.0)))
    # The refined OBB of a +Y-facing portal: thin in Y at ~100, 64 wide in
    # X, 112 tall in Z.
    monkeypatch.setattr(
        grounded_controller, "get_world_bbox_corners",
        lambda entity: [
            (x, y, z)
            for x in (68.0, 132.0)
            for y in (99.5, 100.5)
            for z in (8.0, 120.0)
        ])

    result = grounded_controller._traverse_portal_entry(
        entry,
        entry_color="blue",
        exit_portal=exit_portal,
        operation_name="traverse_portal",
        success_reason="attempted to traverse portal",
    )

    assert not result.ok
    assert result.reason == "portal is too far away after approach"
    assert not _METRIC_NUMBER.search(result.reason)
    assert result.final_distance == pytest.approx(
        ((5000.0 - 100.0) ** 2 + (5000.0 - 100.0) ** 2) ** 0.5)
