from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest

from pbench.control.common.conditions import NearPoint
from pbench.control.common.types import MovementTarget
from pbench.control.controller.movement import estimated_enter_hold_seconds
from pbench.control import (
    Action,
    ControlConfig,
    ControlResult,
    EntityRef,
    InstanceRef,
    PlayerPose,
    GameController,
    ProjectedInstance,
    ResolvedAction,
    extract_instance_bbox_batch,
    select_instance_bbox_classnames,
)
from pbench.control.grounded_control import dispatch_grounded

# Held-object stubs for the pickup/placement/throw precondition checks.
_HELD_CLASSNAMES = {
    "cube": "prop_weighted_cube",
    "monster box": "prop_monster_box",
    "turret": "npc_portal_turret_floor",
}


def _held(kind, *, targetname=None, entity_index=None):
    classname = _HELD_CLASSNAMES[kind]
    return (
        EntityRef(
            targetname=targetname or f"{kind.replace(' ', '_')}-1",
            entity_index=entity_index if entity_index is not None else 9,
        ),
        classname,
    )


def test_segmentation_snapshot_returns_json_compatible_frame_objects(controller):
    refs = (
        InstanceRef(42, "prop_weighted_cube", "cube-1"),
        InstanceRef(51, "npc_portal_turret_floor", ""),
    )
    projections = tuple(
        ProjectedInstance(
            instance_id=ref.entity_index,
            targetname=ref.targetname,
            classname=ref.classname,
            entity_index=ref.entity_index,
            segments=(((0.1, 0.2), (0.3, 0.4)),),
        )
        for ref in refs
    )
    result = controller.perception._segmentation_snapshot((1280, 720), projections)

    assert result["image_size"] == [1280, 720]
    assert isinstance(result["snapshot_id"], str) and result["snapshot_id"]
    assert result["objects"] == [
        {
            "bbox_label": 1,
            "bbox_color_rgb": [255, 255, 0],
            "entity_info": {
                "targetname": "cube-1",
                "entity_index": 42,
                "prop_class": "prop_weighted_cube",
                "model": None,
                "semantic_class": "weighted_cube",
            },
            "segments": [[[0.1, 0.2], [0.3, 0.4]]],
        },
        {
            "bbox_label": 2,
            "bbox_color_rgb": [0, 255, 255],
            "entity_info": {
                "targetname": None,
                "entity_index": 51,
                "prop_class": "npc_portal_turret_floor",
                "model": None,
                "semantic_class": "turret",
            },
            "segments": [[[0.1, 0.2], [0.3, 0.4]]],
        },
    ]
    json.dumps(result)
    assert controller.perception._latest_segmentation == result


def test_segmentation_snapshot_keeps_an_independent_complete_snapshot(controller):
    result = controller.perception._segmentation_snapshot((640, 360), ())
    snapshot = controller.perception._latest_segmentation
    result["image_size"][0] = 1
    result["objects"].append({"bbox_label": 99})

    assert snapshot is not result
    assert snapshot == {
        "snapshot_id": snapshot["snapshot_id"],
        "image_size": [640, 360],
        "objects": [],
    }


def test_failed_segmentation_does_not_replace_latest_snapshot(
    controller, monkeypatch
):
    previous = {"snapshot_id": "previous", "image_size": [1, 1], "objects": []}
    controller.perception._latest_segmentation = previous
    monkeypatch.setattr(
        controller,
        "_wait_for_player_view_ready",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("failed")),
    )

    with pytest.raises(RuntimeError, match="failed"):
        controller.get_perception((640, 360))

    assert controller.perception._latest_segmentation is previous


def testresolve_bbox_label_uses_latest_snapshot_and_checks_prop_class(controller):
    controller.perception._latest_segmentation = {
        "snapshot_id": "obs-1",
        "image_size": [960, 540],
        "objects": [{
            "bbox_label": 4,
            "entity_info": {
                "targetname": "floor-1",
                "entity_index": 41,
                "prop_class": "prop_floor_button",
                "semantic_class": "floor_button",
            },
            "segments": [],
        }],
    }

    assert controller.resolve_bbox_label(
        4,
        expected_prop_classes=("prop_floor_button",),
    ) == EntityRef(targetname=None, entity_index=41)
    with pytest.raises(ValueError, match="expected one of"):
        controller.resolve_bbox_label(
            4,
            expected_prop_classes=("prop_floor_cube_button",),
        )


def test_step_on_floor_button_accepts_frame_index_and_rejects_cube_button(
    grounded_controller, monkeypatch
):
    grounded_controller.perception._latest_segmentation = {
        "snapshot_id": "obs-1",
        "image_size": [960, 540],
        "objects": [
            {
                "bbox_label": 1,
                "entity_info": {
                    "targetname": "floor-1",
                    "entity_index": 41,
                    "prop_class": "prop_floor_button",
                    "semantic_class": "floor_button",
                },
                "segments": [],
            },
            {
                "bbox_label": 2,
                "entity_info": {
                    "targetname": "cube-button-1",
                    "entity_index": 42,
                    "prop_class": "prop_floor_cube_button",
                    "semantic_class": "cube_button",
                },
                "segments": [],
            },
        ],
    }
    monkeypatch.setattr(
        grounded_controller,
        "get_entity_classname",
        lambda entity: "prop_floor_button" if entity.entity_index == 41 else "prop_floor_cube_button",
    )
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: (10.0, 20.0, 8.0))
    monkeypatch.setattr(grounded_controller, "level_view", lambda **kw: ControlResult(True))
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda *_args, **_kwargs: ControlResult(True, "reached", 4.0),
    )

    assert grounded_controller.step_on_floor_button(bbox_label=1).ok
    with pytest.raises(ValueError, match="prop_floor_button"):
        grounded_controller.step_on_floor_button(bbox_label=2)


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"targetname": "cube"}, EntityRef(targetname="cube")),
        ({"entity_index": 12}, EntityRef(entity_index=12)),
        (
            {"targetname": "cube", "entity_index": 12},
            EntityRef(targetname="cube", entity_index=12),
        ),
    ],
)
def test_entity_info_accepts_supported_identities(kwargs, expected):
    assert EntityRef(**kwargs) == expected


@pytest.mark.parametrize(
    ("kwargs", "exception"),
    [
        ({}, ValueError),
        ({"targetname": ""}, ValueError),
        ({"targetname": 4}, TypeError),
        ({"entity_index": -1}, ValueError),
        ({"entity_index": True}, ValueError),
        ({"entity_index": "4"}, ValueError),
    ],
)
def test_entity_info_rejects_invalid_identities(kwargs, exception):
    with pytest.raises(exception):
        EntityRef(**kwargs)


def test_entity_info_from_value_preserves_instance_and_parses_mapping():
    existing = EntityRef(targetname="cube", entity_index=7)
    assert EntityRef.from_value(existing) is existing
    assert EntityRef.from_value(
        {"targetname": "button", "entity_index": 8}
    ) == EntityRef(
        targetname="button",
        entity_index=8,
    )


@pytest.mark.parametrize("wrong_key", ["ent_index", "entindex"])
def test_entity_info_from_value_rejects_noncanonical_entity_index(wrong_key):
    with pytest.raises(ValueError, match="exact key 'entity_index'"):
        EntityRef.from_value({wrong_key: 3})


def test_player_pose_parses_valid_payload():
    payload = {
        "ok": True,
        "view_ready": True,
        "origin": [1, 2, 3],
        "angles": [4, 5, 6],
        "eye_position": [7, 8, 9],
        "eye_angles": [10, 11, 12],
        "extra": "kept",
    }
    pose = PlayerPose.from_payload(payload)
    assert pose.origin == (1.0, 2.0, 3.0)
    assert pose.eye_angles == (10.0, 11.0, 12.0)
    assert pose.raw is payload


@pytest.mark.parametrize(
    "payload",
    [
        {"ok": False, "view_ready": True},
        {"ok": True, "view_ready": False},
        {
            "ok": True,
            "view_ready": True,
            "origin": [1, 2],
            "angles": [0, 0, 0],
            "eye_position": [0, 0, 0],
            "eye_angles": [0, 0, 0],
        },
    ],
)
def test_player_pose_rejects_unavailable_or_incomplete_payload(payload):
    with pytest.raises(RuntimeError):
        PlayerPose.from_payload(payload)


def test_instance_class_selection_defaults_exclude_player():
    selected = select_instance_bbox_classnames(None)
    assert "prop_weighted_cube" in selected
    assert "player" not in selected


def test_instance_class_selection_deduplicates_in_order_and_allows_player():
    assert select_instance_bbox_classnames(
        ["player", "prop_weighted_cube", "player"]
    ) == ("player", "prop_weighted_cube")


@pytest.mark.parametrize("value", ["player", ["not-a-class"], [7]])
def test_instance_class_selection_rejects_invalid_values(value):
    with pytest.raises((TypeError, ValueError)):
        select_instance_bbox_classnames(value)


def test_instance_bbox_batch_parser_ignores_diagnostics():
    payload = {"entity_index": 42, "classname": "prop_weighted_cube"}
    output = "\n".join(
        [
            "before",
            "__PBENCH_INSTANCE_BBOX_BEGIN__",
            "ppmod diagnostic",
            "__PBENCH_INSTANCE_BBOX_INSTANCE__" + json.dumps(payload),
            "__PBENCH_INSTANCE_BBOX_END__",
            "after",
        ]
    )
    assert extract_instance_bbox_batch(output) == [payload]


@pytest.mark.parametrize(
    ("output", "message"),
    [
        ("diagnostic only", "begin marker"),
        (
            "__PBENCH_INSTANCE_BBOX_BEGIN__\nScript terminated by SQQuerySuspend",
            "execution budget",
        ),
        (
            "__PBENCH_INSTANCE_BBOX_BEGIN__\n__PBENCH_INSTANCE_BBOX_INSTANCE__{bad}\n"
            "__PBENCH_INSTANCE_BBOX_END__",
            "malformed entity JSON",
        ),
        (
            "__PBENCH_INSTANCE_BBOX_BEGIN__\n"
            "__PBENCH_INSTANCE_BBOX_ERROR__{\"error\":\"boom\"}\n"
            "__PBENCH_INSTANCE_BBOX_END__",
            "boom",
        ),
    ],
)
def test_instance_bbox_batch_parser_reports_protocol_failures(output, message):
    with pytest.raises(RuntimeError, match=message):
        extract_instance_bbox_batch(output)


def test_controller_initialization_loads_required_vscripts(fake_control, fake_console):
    GameController(fake_control, fake_console)
    commands = [command for command, _ in fake_console.commands]
    assert "script_execute pbench/core" in commands
    assert "script_execute pbench/control/api" in commands
    assert commands[-1] == "script PBench.PlayerView.Ensure()"


def test_controller_can_reuse_environment_bootstrap(fake_control, fake_console):
    GameController(fake_control, fake_console, ensure_vscript=False)
    assert fake_console.commands == []


def test_crouch_calls_are_idempotent(controller, fake_control):
    assert controller.crouch().ok
    assert controller.crouch().ok
    assert controller.uncrouch().ok
    assert controller.uncrouch().ok
    names = [call[0] for call in fake_control.calls]
    assert names == ["start_duck", "end_duck"]


def test_read_pose_without_wait_uses_pose_json(fake_control, fake_console):
    controller = GameController(fake_control, fake_console)
    fake_console.responses.append(
        'console prefix {"ok":true,"view_ready":true,"origin":[1,2,3],'
        '"angles":[0,90,0],"eye_position":[1,2,4],"eye_angles":[0,90,0]} suffix'
    )
    pose = controller.read_pose(wait_for_view=False)
    assert pose.origin == (1.0, 2.0, 3.0)
    assert fake_console.commands[-1][0] == "script printl(PBench.ApiControl.PoseJson())"


def test_read_pose_retries_transient_console_timeouts(fake_control, monkeypatch):
    from pbench.control.controller import world_queries

    class FlakyConsole:
        def __init__(self):
            self.timeouts = 0

        def command(self, command, **kwargs):
            if "PoseJson" not in command:
                return ""
            if self.timeouts < 2:
                self.timeouts += 1
                raise TimeoutError("engine frame spike")
            return (
                '{"ok":true,"view_ready":true,"origin":[1,2,3],'
                '"angles":[0,0,0],"eye_position":[1,2,4],"eye_angles":[0,0,0]}'
            )

    monkeypatch.setattr(
        world_queries, "POSE_QUERY_ATTEMPTS", ((1.0, 0.0), (1.0, 0.0), (1.0, 0.0))
    )
    controller = GameController(fake_control, FlakyConsole())

    pose = controller.read_pose(wait_for_view=False)

    assert pose.origin == (1.0, 2.0, 3.0)


def test_read_pose_raises_after_exhausting_retries(fake_control, monkeypatch):
    from pbench.control.controller import world_queries

    class DeadConsole:
        def command(self, command, **kwargs):
            if "PoseJson" in command:
                raise TimeoutError("engine stall")
            return ""

    monkeypatch.setattr(
        world_queries, "POSE_QUERY_ATTEMPTS", ((1.0, 0.0), (1.0, 0.0), (1.0, 0.0))
    )
    controller = GameController(fake_control, DeadConsole())

    with pytest.raises(TimeoutError, match="PoseJson unresponsive"):
        controller.read_pose(wait_for_view=False)


@pytest.mark.parametrize(
    ("direction", "expected_pitch"),
    [("up", -15.0), ("down", 35.0)],
)
def test_turn_vertical_is_relative_to_current_pitch(
    controller,
    monkeypatch,
    direction,
    expected_pitch,
):
    from pbench.control import ControlResult

    pose = PlayerPose(
        origin=(0.0, 0.0, 0.0),
        angles=(10.0, 30.0, 0.0),
        eye_position=(1.0, 2.0, 3.0),
        eye_angles=(10.0, 30.0, 0.0),
        raw={},
    )
    aimed_points = []
    monkeypatch.setattr(controller, "read_pose", lambda: pose)
    monkeypatch.setattr(
        controller,
        "level_view",
        lambda **_kwargs: pytest.fail("vertical turn must not level pitch"),
    )
    monkeypatch.setattr(
        controller,
        "_aim_angles",
        lambda yaw, pitch, **_kwargs: aimed_points.append((yaw, pitch))
        or ControlResult(True, "view aligned"),
    )

    result = controller.turn(direction, 25.0)

    assert result.ok
    assert aimed_points == [(None, expected_pitch)]


def test_get_entity_classname_resolves_identified_entity(
    grounded_controller,
    fake_console,
):
    fake_console.responses.append(
        '{"hit":true,"targetname":"cube-button-1","entity_index":30,'
        '"classname":"prop_floor_cube_button"}'
    )

    classname = grounded_controller.get_entity_classname(
        EntityRef(targetname="cube-button-1", entity_index=30)
    )

    assert classname == "prop_floor_cube_button"
    assert "GetEntityClassnameJson" in fake_console.commands[-1][0]


def test_get_center_accepts_synthetic_geometry_without_engine_index(
    grounded_controller,
    fake_console,
):
    # pbench_plane / pbench_volume have no engine entity; the VScript center
    # query answers from its geometry tables with a placeholder index.
    fake_console.responses.append(
        '{"hit":true,"targetname":"portal-wall-a","entity_index":-1,'
        '"center":[100.0,-25.0,64.0]}'
    )

    center = grounded_controller.get_center("portal-wall-a", None)

    assert center == (100.0, -25.0, 64.0)
    command = fake_console.commands[-1][0]
    assert "GetEntityCenterJson" in command
    assert "portal-wall-a" in command


def test_aim_at_entity_aims_at_synthetic_geometry_center(
    controller,
    fake_console,
    monkeypatch,
):
    fake_console.responses.append(
        '{"hit":true,"targetname":"volume-checkpoint","entity_index":-1,'
        '"center":[0.0,500.0,32.0]}'
    )
    aimed = []
    monkeypatch.setattr(
        controller,
        "aim_at",
        lambda point, **_kwargs: aimed.append(point)
        or ControlResult(True, "view aligned"),
    )

    result = controller.aim_at_entity(
        EntityRef(targetname="volume-checkpoint", entity_index=None)
    )

    assert result.ok
    assert aimed == [(0.0, 500.0, 32.0)]


def test_turn_vertical_clamps_source_pitch(controller, monkeypatch):
    from pbench.control import ControlResult

    pose = PlayerPose(
        origin=(0.0, 0.0, 0.0),
        angles=(-80.0, 0.0, 0.0),
        eye_position=(0.0, 0.0, 0.0),
        eye_angles=(-80.0, 0.0, 0.0),
        raw={},
    )
    aimed_points = []
    monkeypatch.setattr(controller, "read_pose", lambda: pose)
    monkeypatch.setattr(
        controller,
        "_aim_angles",
        lambda yaw, pitch, **_kwargs: aimed_points.append((yaw, pitch))
        or ControlResult(True, "view aligned"),
    )

    assert controller.turn("up", 30.0).ok
    assert aimed_points == [(None, -89.0)]


@pytest.mark.parametrize("direction,sign", [("left", 1), ("right", -1)])
def test_turn_about_face_uses_one_alignment(controller, monkeypatch, direction, sign):
    from pbench.control import ControlResult

    state = {"yaw": 30.0}
    aimed_points = []

    def fake_read_pose():
        return PlayerPose(
            origin=(0.0, 0.0, 0.0),
            angles=(0.0, state["yaw"], 0.0),
            eye_position=(1.0, 2.0, 3.0),
            eye_angles=(0.0, state["yaw"], 0.0),
            raw={},
        )

    def fake_aim_at(yaw, pitch, **_kwargs):
        state["yaw"] = yaw
        aimed_points.append((yaw, pitch))
        return ControlResult(True, "view aligned")

    monkeypatch.setattr(controller, "read_pose", fake_read_pose)
    monkeypatch.setattr(controller, "level_view",
                        lambda **_kwargs: pytest.fail("yaw turn must not level pitch"))
    monkeypatch.setattr(controller, "_aim_angles", fake_aim_at)

    # 179 degrees stays one closed-loop turn.
    assert controller.turn(direction, 179.0).ok
    assert len(aimed_points) == 1

    # Avoid the wrap seam with one fixed target and no intermediate stop.
    state["yaw"] = 30.0
    result = controller.turn(direction, 180.0)
    assert result.ok
    assert result.reason == f"turned {direction} 180 degrees"
    assert len(aimed_points) == 2
    assert aimed_points[1:] == [(30.0 + sign * 179.0, None)]


def test_turn_horizontal_preserves_current_pitch(controller, monkeypatch):
    from pbench.control import ControlResult

    pose = PlayerPose(
        origin=(0.0, 0.0, 0.0),
        angles=(-30.0, 10.0, 0.0),
        eye_position=(0.0, 0.0, 0.0),
        eye_angles=(-30.0, 10.0, 0.0),
        raw={},
    )
    aimed_points = []
    monkeypatch.setattr(controller, "read_pose", lambda: pose)
    monkeypatch.setattr(
        controller,
        "level_view",
        lambda **_kwargs: pytest.fail("yaw turn must not level pitch"),
    )
    monkeypatch.setattr(
        controller,
        "_aim_angles",
        lambda yaw, pitch, **_kwargs: aimed_points.append((yaw, pitch))
        or ControlResult(True, "view aligned"),
    )

    result = controller.turn("left", 45.0)

    assert result.ok
    assert aimed_points == [(55.0, None)]


def test_traverse_portal_selects_requested_color(grounded_controller, monkeypatch):
    from pbench.control import ControlResult

    entry = {
        "entity_index": 10,
        "origin": (1.0, 2.0, 3.0),
        "forward": (1.0, 0.0, 0.0),
    }
    exit_portal = {
        "entity_index": 11,
        "origin": (4.0, 5.0, 6.0),
        "forward": (-1.0, 0.0, 0.0),
    }
    queries = []
    traversal = []

    def get_transform(color):
        queries.append(color)
        return entry if color == "blue" else exit_portal

    monkeypatch.setattr(grounded_controller, "get_portal_transform", get_transform)
    monkeypatch.setattr(grounded_controller, "is_portal_traversable", lambda _color: True)
    monkeypatch.setattr(
        grounded_controller,
        "_traverse_portal_entry",
        lambda selected, **kwargs: traversal.append((selected, kwargs))
        or ControlResult(True, "traversed"),
    )

    result = grounded_controller.traverse_portal("BLUE")

    assert result.ok
    assert queries == ["blue", "orange"]
    assert traversal[0][0] is entry
    assert traversal[0][1]["entry_color"] == "blue"
    assert traversal[0][1]["exit_portal"] is exit_portal


def test_traverse_portal_can_select_orange_as_entry(grounded_controller, monkeypatch):
    from pbench.control import ControlResult

    blue = {
        "entity_index": 10,
        "origin": (1.0, 2.0, 3.0),
        "forward": (1.0, 0.0, 0.0),
    }
    orange = {
        "entity_index": 11,
        "origin": (4.0, 5.0, 6.0),
        "forward": (-1.0, 0.0, 0.0),
    }
    queries = []
    selected = []
    monkeypatch.setattr(
        grounded_controller,
        "get_portal_transform",
        lambda color: queries.append(color) or {"blue": blue, "orange": orange}[color],
    )
    monkeypatch.setattr(grounded_controller, "is_portal_traversable", lambda _color: True)
    monkeypatch.setattr(
        grounded_controller,
        "_traverse_portal_entry",
        lambda entry, **kwargs: selected.append((entry, kwargs))
        or ControlResult(True, "traversed"),
    )

    assert grounded_controller.traverse_portal("orange").ok
    assert queries == ["orange", "blue"]
    assert selected[0][0] is orange
    assert selected[0][1]["entry_color"] == "orange"
    assert selected[0][1]["exit_portal"] is blue


@pytest.mark.parametrize(
    ("transforms", "reason"),
    [
        ({"blue": None}, "blue entry portal is unavailable"),
        (
            {
                "blue": {
                    "entity_index": 10,
                    "origin": (1.0, 2.0, 3.0),
                    "forward": (1.0, 0.0, 0.0),
                },
                "orange": None,
            },
            "orange exit portal is unavailable",
        ),
        (
            {
                "blue": {
                    "entity_index": 10,
                    "origin": (0.0, 0.0, 0.0),
                    "forward": (1.0, 0.0, 0.0),
                },
            },
            "blue entry portal is unavailable",
        ),
    ],
)
def test_traverse_portal_requires_two_nonzero_portals(
    grounded_controller,
    monkeypatch,
    transforms,
    reason,
):
    monkeypatch.setattr(
        grounded_controller,
        "get_portal_transform",
        lambda color: transforms.get(color),
    )

    result = grounded_controller.traverse_portal("blue")

    assert not result.ok
    assert result.reason == reason


def test_traverse_portal_rejects_unknown_color(grounded_controller):
    with pytest.raises(ValueError, match="blue.*orange"):
        grounded_controller.traverse_portal("green")


@pytest.mark.parametrize(("reported", "expected"), [("true", True), ("false", False)])
def test_is_portal_traversable_reads_tokenized_async_result(
    grounded_controller,
    fake_console,
    reported,
    expected,
):
    state = {"token": None}

    def send(command):
        fake_console.commands.append((command, {}))
        state["token"] = command.rsplit('"', 2)[1]

    def poll_raw_text():
        token = state["token"]
        return f"noise\n__PBENCH_PORTAL_TRAVERSABLE__{token}:{reported}\r\n"

    fake_console.send = send
    fake_console.poll_raw_text = poll_raw_text

    assert grounded_controller.is_portal_traversable("BLUE") is expected
    assert "ProbePortalTraversable" in fake_console.commands[-1][0]


def test_is_portal_traversable_timeout_is_unknown(grounded_controller, fake_console):
    fake_console.send = lambda command: fake_console.commands.append((command, {}))
    fake_console.poll_raw_text = lambda: ""

    assert grounded_controller.is_portal_traversable("blue", timeout_s=0.0) is None


def test_traverse_portal_stops_when_pair_is_inactive(grounded_controller, monkeypatch):
    transforms = {
        "blue": {
            "entity_index": 10,
            "origin": (1.0, 2.0, 3.0),
            "forward": (1.0, 0.0, 0.0),
        },
        "orange": {
            "entity_index": 11,
            "origin": (4.0, 5.0, 6.0),
            "forward": (-1.0, 0.0, 0.0),
        },
    }
    monkeypatch.setattr(
        grounded_controller,
        "get_portal_transform",
        lambda color: transforms[color],
    )
    monkeypatch.setattr(grounded_controller, "is_portal_traversable", lambda _color: False)
    monkeypatch.setattr(
        grounded_controller,
        "_traverse_portal_entry",
        lambda *_args, **_kwargs: pytest.fail("inactive portal must not be traversed"),
    )

    result = grounded_controller.traverse_portal("blue")

    assert not result.ok
    assert result.reason == "blue portal is not part of an active traversable pair"


def test_floor_portal_uses_region_move_before_fixed_traversal(
    grounded_controller,
    monkeypatch,
):
    entry = {
        "entity_index": 10,
        "origin": (100.0, 100.0, 0.0),
        "forward": (0.0, 0.0, 1.0),
    }
    exit_portal = {
        "entity_index": 11,
        "origin": (200.0, 200.0, 0.0),
        "forward": (1.0, 0.0, 0.0),
    }
    pose = PlayerPose(
        origin=(0.0, 0.0, 0.0),
        angles=(0.0, 0.0, 0.0),
        eye_position=(0.0, 0.0, 64.0),
        eye_angles=(0.0, 0.0, 0.0),
        raw={},
    )
    approach_point = (50.0, 50.0, 0.0)
    move_calls = []
    face_calls = []
    held_keys = []
    sleeps = []
    monkeypatch.setattr(grounded_controller, "get_world_bbox_corners", lambda _entity: [(0, 0, 0)] * 8)
    monkeypatch.setattr(
        grounded_controller,
        "_floor_portal_approach_point",
        lambda *_args: (approach_point, ((0.0, 0.0, 0.0),) * 4),
    )
    monkeypatch.setattr(grounded_controller, "read_pose", lambda: pose)
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda point, **kwargs: move_calls.append((point, kwargs))
        or ControlResult(True, "target region reached", 10.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "face_point",
        lambda *_args, **_kwargs: face_calls.append(True)
        or ControlResult(True, "view aligned"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "_hold_movement_key",
        lambda key, duration: held_keys.append((key, duration)),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **_kwargs: ControlResult(True, "pitch leveled"),
    )
    monkeypatch.setattr(
        "pbench.control.grounded_control.portal.time.sleep",
        lambda duration: sleeps.append(duration),
    )

    config = ControlConfig(
        portal_post_traversal_level_pitch_delay_s=0.0,
    )
    result = grounded_controller._traverse_portal_entry(
        entry,
        entry_color="blue",
        exit_portal=exit_portal,
        config=config,
        operation_name="traverse_portal",
        success_reason="went through blue portal",
    )

    assert result.ok
    assert len(move_calls) == 1
    assert move_calls[0][0] == approach_point
    assert move_calls[0][1]["config"] is config
    assert callable(move_calls[0][1]["terminal_condition"])
    assert face_calls == [True]
    assert held_keys == [
        (
            "w",
            estimated_enter_hold_seconds(
                math.hypot(100.0, 100.0),
                config.portal_enter_hold_constant_s,
                config,
            ),
        )
    ]
    assert sleeps == [0.0]


def test_portal_region_move_failure_stops_before_traversal(
    grounded_controller,
    monkeypatch,
):
    entry = {
        "entity_index": 10,
        "origin": (100.0, 100.0, 32.0),
        "forward": (1.0, 0.0, 0.0),
    }
    exit_portal = {
        "entity_index": 11,
        "origin": (200.0, 200.0, 32.0),
        "forward": (-1.0, 0.0, 0.0),
    }
    move_calls = []
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda point, **kwargs: move_calls.append((point, kwargs))
        or ControlResult(False, "timed out", 40.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "face_point",
        lambda *_args, **_kwargs: pytest.fail(
            "failed approach must not align or traverse"
        ),
    )
    # The refined portal OBB: thin along the +X opening normal at x~100,
    # 64 wide in Y, 112 tall in Z.
    monkeypatch.setattr(
        grounded_controller,
        "get_world_bbox_corners",
        lambda _entity: [
            (x, y, z)
            for x in (99.5, 100.5)
            for y in (68.0, 132.0)
            for z in (-24.0, 88.0)
        ],
    )

    config = ControlConfig()
    result = grounded_controller._traverse_portal_entry(
        entry,
        entry_color="blue",
        exit_portal=exit_portal,
        config=config,
        operation_name="traverse_portal",
        success_reason="went through blue portal",
    )

    assert not result.ok
    assert result.reason == "traverse_portal approach failed: timed out"
    assert result.final_distance == pytest.approx(40.0)
    assert len(move_calls) == 1
    assert move_calls[0][0] == (164.0, 100.0, 32.0)
    assert move_calls[0][1]["config"] is config
    assert callable(move_calls[0][1]["terminal_condition"])


def test_wall_portal_region_is_the_expanded_portal_box(
    grounded_controller,
    monkeypatch,
):
    entry = {
        "entity_index": 10,
        "origin": (100.0, 100.0, 32.0),
        "forward": (1.0, 0.0, 0.0),
    }
    exit_portal = {
        "entity_index": 11,
        "origin": (200.0, 200.0, 32.0),
        "forward": (-1.0, 0.0, 0.0),
    }
    monkeypatch.setattr(
        grounded_controller,
        "get_world_bbox_corners",
        lambda _entity: [
            (x, y, z)
            for x in (99.5, 100.5)
            for y in (68.0, 132.0)
            for z in (-24.0, 88.0)
        ],
    )
    captured = {}

    def fake_move_to(point, *, terminal_condition, config=None, stop_on_arrival=False):
        captured["point"] = tuple(point)
        captured["condition"] = terminal_condition
        return ControlResult(False, "unused", 0.0)

    monkeypatch.setattr(grounded_controller, "move_to", fake_move_to)
    grounded_controller._traverse_portal_entry(
        entry,
        entry_color="blue",
        exit_portal=exit_portal,
        config=ControlConfig(),
        operation_name="traverse_portal",
        success_reason="went through blue portal",
    )

    def pose_at(x, y, z):
        return PlayerPose(
            origin=(x, y, z),
            angles=(0.0, 0.0, 0.0),
            eye_position=(x, y, z + 64.0),
            eye_angles=(0.0, 0.0, 0.0),
            raw={},
        )

    region = captured["condition"]
    # Region box: x [52.5, 260.5], y [36, 164], z [-56, 120].
    assert captured["point"] == (164.0, 100.0, 32.0)
    assert region(pose_at(140.0, 100.0, 32.0))
    assert region(pose_at(220.0, 130.0, 0.0))
    # 240 units to the side is inside the retired 256-radius disc but far
    # outside the portal's expanded footprint.
    assert not region(pose_at(140.0, 340.0, 32.0))
    # Behind the wall plane is never approach territory.
    assert not region(pose_at(30.0, 100.0, 32.0))


def test_move_to_stops_after_entering_tolerance_region(
    controller,
    fake_control,
    monkeypatch,
):
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(160.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(160.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _duration: None)

    result = controller.move_to(
        (200.0, 0.0, 0.0),
        terminal_condition=NearPoint((200.0, 0.0, 0.0), 48.0),
        timeout_s=1.0,
        config=ControlConfig(
            move_query_interval_near_s=0.0, move_query_interval_far_s=0.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(40.0)
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w",
        "end_moving_w",
    ]


def test_move_to_does_not_inject_input_when_already_inside_region(
    controller,
    fake_control,
    monkeypatch,
):
    monkeypatch.setattr(
        controller,
        "read_pose",
        lambda **_kwargs: PlayerPose(
            origin=(10.0, 10.0, 0.0),
            angles=(0.0, 0.0, 0.0),
            eye_position=(10.0, 10.0, 64.0),
            eye_angles=(0.0, 0.0, 0.0),
            raw={},
        ),
    )

    result = controller.move_to(
        (20.0, 20.0, 0.0),
        terminal_condition=NearPoint((20.0, 20.0, 0.0), 16.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(math.sqrt(200.0))
    assert fake_control.calls == []


def test_move_to_polls_coarsely_while_far_and_finely_when_near(
    controller,
    fake_control,
    monkeypatch,
):
    sleeps = []
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(250.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(250.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(310.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(310.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(360.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(360.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr(
        "pbench.control.controller.game.time.sleep",
        lambda duration: sleeps.append(duration),
    )

    result = controller.move_to(
        (400.0, 0.0, 0.0),
        terminal_condition=NearPoint((400.0, 0.0, 0.0), 48.0),
        timeout_s=1.0,
        config=ControlConfig(
            move_query_interval_near_s=0.1,
            move_query_interval_far_s=0.3,
            move_query_near_distance_units=100.0,
        ),
    )

    # 400/150 units out poll coarsely; 90 polls finely; 40 satisfies the
    # near-point condition and stops the walk.
    assert result.ok
    assert sleeps == [0.3, 0.3, 0.1]


def test_move_to_completes_on_a_region_before_reaching_the_point(
    controller,
    fake_control,
    monkeypatch,
):
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(100.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(100.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _duration: None)

    def past_the_marker(pose) -> bool:
        return pose.origin[0] >= 80.0

    result = controller.move_to(
        (300.0, 0.0, 0.0),
        terminal_condition=past_the_marker,
        timeout_s=1.0,
        config=ControlConfig(
            move_query_interval_near_s=0.0, move_query_interval_far_s=0.0),
    )

    # The region fires 200 units short of the steering point; the walk
    # reports its distance to that point, not to the region.
    assert result.ok
    assert result.final_distance == pytest.approx(200.0)
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w",
        "end_moving_w",
    ]


@pytest.mark.parametrize(
    ("target_yaw", "max_yaw_step", "expected_du"),
    [
        (30.0, 12.0, -12),
        (-20.0, 12.0, 12),
        (7.0, 12.0, -4),
    ],
)
def test_move_to_uses_common_view_budget_and_near_damping(
    controller,
    fake_control,
    monkeypatch,
    target_yaw,
    max_yaw_step,
    expected_du,
):
    radius = 200.0
    target = (
        radius * math.cos(math.radians(target_yaw)),
        radius * math.sin(math.radians(target_yaw)),
        0.0,
    )
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=target,
                angles=(0.0, target_yaw, 0.0),
                eye_position=(target[0], target[1], 64.0),
                eye_angles=(0.0, target_yaw, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _duration: None)

    result = controller.move_to(
        target,
        terminal_condition=NearPoint(target, 1.0),
        timeout_s=1.0,
        config=ControlConfig(
            mouse_degrees_per_unit=1.0,
            view_max_step_deg=max_yaw_step,
            move_query_interval_near_s=0.0,
            move_query_interval_far_s=0.0,
        ),
    )

    assert result.ok
    mouse_calls = [call for call in fake_control.calls if call[0] == "move_mouse"]
    assert sum(call[1] for call in mouse_calls) == expected_du
    assert all(call[2] == 0 for call in mouse_calls)
    assert not any(
        call[0] in {"start_moving_a", "start_moving_s", "start_moving_d"}
        for call in fake_control.calls
    )


def test_move_to_turns_to_face_the_target_before_walking(
    controller,
    fake_control,
    monkeypatch,
):
    target = (0.0, 200.0, 0.0)
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(0.0, 90.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(0.0, 90.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=target,
                angles=(0.0, 90.0, 0.0),
                eye_position=(0.0, 200.0, 64.0),
                eye_angles=(0.0, 90.0, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _duration: None)

    result = controller.move_to(
        target,
        terminal_condition=NearPoint(target, 1.0),
        timeout_s=1.0,
        config=ControlConfig(
            mouse_degrees_per_unit=1.0,
            view_max_step_deg=12.0,
            move_query_interval_near_s=0.0,
            move_query_interval_far_s=0.0,
        ),
    )

    # A 90-degree yaw error is turned away first; only once the view
    # reads aligned does walking begin.
    assert result.ok
    assert [call[0] for call in fake_control.calls] == [
        "move_mouse",
        "move_mouse",
        "move_mouse",
        "start_moving_w",
        "end_moving_w",
    ]


def test_move_to_never_touches_pitch_while_walking(
    controller,
    fake_control,
    monkeypatch,
):
    target = (200.0, 0.0, 0.0)
    poses = iter(
        [
            PlayerPose(
                origin=(0.0, 0.0, 0.0),
                angles=(60.0, 0.0, 0.0),
                eye_position=(0.0, 0.0, 64.0),
                eye_angles=(60.0, 0.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=target,
                angles=(60.0, 0.0, 0.0),
                eye_position=(200.0, 0.0, 64.0),
                eye_angles=(60.0, 0.0, 0.0),
                raw={},
            ),
        ]
    )
    monkeypatch.setattr(controller, "read_pose", lambda **_kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _duration: None)

    result = controller.move_to(
        target,
        terminal_condition=NearPoint(target, 1.0),
        timeout_s=1.0,
        config=ControlConfig(
            mouse_degrees_per_unit=1.0,
            move_query_interval_near_s=0.0,
            move_query_interval_far_s=0.0,
        ),
    )

    # Pitched 60 degrees down with yaw already aligned: walking starts
    # immediately and no vertical mouse movement is ever sent.
    assert result.ok
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w", "end_moving_w"]


@pytest.mark.parametrize("requested_distance,expected_distance", [(None, 112.0), (72.0, 72.0)])
def test_pickup_cube_uses_center_and_interaction_tolerance(
    grounded_controller,
    fake_control,
    monkeypatch,
    requested_distance,
    expected_distance,
):
    from pbench.control import ControlResult

    payload = {
        "hit": True,
        "classname": "prop_weighted_cube",
        "name": "cube-1",
    }
    center = (120.0, 40.0, 24.0)
    move_calls = []
    aim_calls = []
    monkeypatch.setattr(grounded_controller, "_extract_json", lambda _output: payload)
    monkeypatch.setattr(grounded_controller, "get_held_entity", lambda: None)
    refreshed_center = (125.0, 45.0, 24.0)
    centers = iter((center, refreshed_center))
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: next(centers))
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda point, **kwargs: move_calls.append((point, kwargs))
        or ControlResult(True, "target region reached", 60.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, **kwargs: aim_calls.append((point, kwargs))
        or ControlResult(True, "aimed"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **_kwargs: ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        fake_control,
        "interact",
        lambda: fake_control.calls.append(("interact",)),
        raising=False,
    )

    result = grounded_controller.pickup_cube(
        EntityRef(targetname="cube-1", entity_index=7),
        interaction_approach_distance_units=requested_distance,
    )

    assert result.ok
    assert result.final_distance == pytest.approx(60.0)
    assert move_calls[0][0] == center
    assert move_calls[0][1]["terminal_condition"].tolerance == expected_distance
    assert aim_calls[0][0] == refreshed_center
    assert [call[0] for call in fake_control.calls] == ["interact"]


def test_pickup_cube_stops_when_move_to_fails(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    monkeypatch.setattr(grounded_controller, "level_view", lambda **kw: ControlResult(True))

    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "prop_weighted_cube",
            "name": "cube-1",
        },
    )
    monkeypatch.setattr(grounded_controller, "get_held_entity", lambda: None)
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args: (120.0, 40.0, 24.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda *_args, **_kwargs: ControlResult(False, "timed out", 110.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda *_args, **_kwargs: pytest.fail(
            "aim_at must not run after move_to failure"
        ),
    )

    result = grounded_controller.pickup_cube(EntityRef(entity_index=7))

    assert not result.ok
    assert "move_to failed: timed out" in result.reason
    assert result.final_distance == pytest.approx(110.0)
    assert fake_control.calls == []


def test_pickup_turret_uses_center_with_64_tolerance(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    payload = {
        "hit": True,
        "classname": "npc_portal_turret_floor",
        "name": "turret-1",
        "origin": (100.0, 0.0, 0.0),
        "forward": (1.0, 0.0, 0.0),
    }
    center = (100.0, 0.0, 24.0)
    move_calls = []
    aim_calls = []
    monkeypatch.setattr(grounded_controller, "_extract_json", lambda _output: payload)
    monkeypatch.setattr(grounded_controller, "get_held_entity", lambda: None)
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: center)
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda point, **kwargs: move_calls.append((point, kwargs))
        or ControlResult(True, "target region reached", 55.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, **kwargs: aim_calls.append((point, kwargs))
        or ControlResult(True, "aimed"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **_kwargs: ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        fake_control,
        "interact",
        lambda: fake_control.calls.append(("interact",)),
        raising=False,
    )

    result = grounded_controller.pickup_turret(
        EntityRef(targetname="turret-1", entity_index=50),
        config=ControlConfig(interaction_approach_distance_units=64.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(55.0)
    assert move_calls[0][0] == center
    assert move_calls[0][1]["terminal_condition"].tolerance == 64.0
    assert aim_calls[0][0] == center
    assert [call[0] for call in fake_control.calls] == ["interact"]


def test_get_held_entity_parses_identity_and_classname(controller, fake_console):
    fake_console.responses = [
        '{"hit":true,"targetname":"cube-1","entity_index":7,'
        '"classname":"prop_weighted_cube"}',
    ]

    held = controller.get_held_entity()

    assert held == (EntityRef("cube-1", 7), "prop_weighted_cube")
    assert any(
        "PBench.ApiControl.HeldEntityJson()" in command
        for command, _kwargs in fake_console.commands
    )


def test_get_held_entity_returns_none_when_nothing_is_held(
        controller, fake_console):
    fake_console.responses = ['{"hit":false,"reason":"nothing is held"}']
    assert controller.get_held_entity() is None


def test_get_held_entity_rejects_incomplete_response(
        controller, fake_console, capsys):
    fake_console.responses = ['{"hit":true,"classname":"prop_weighted_cube"}']
    with pytest.raises(RuntimeError) as excinfo:
        controller.get_held_entity()
    assert str(excinfo.value) == "held-entity response is incomplete"
    # The payload (with its entity identity) stays in the debug log only.
    assert "entity_index" not in str(excinfo.value)


def test_get_door_player_passed_reads_the_flag(controller, fake_console):
    fake_console.responses = [
        '{"hit":true,"targetname":"exit_door_1","entity_index":12,'
        '"player_passed":true}',
    ]
    assert controller.get_door_player_passed(
        EntityRef("exit_door_1", 12)) is True
    assert any(
        "PBench.ApiControl.DoorPlayerPassedJson(" in command
        for command, _kwargs in fake_console.commands
    )


def test_get_door_player_passed_returns_none_when_unreadable(
        controller, fake_console):
    fake_console.responses = [
        '{"hit":false,"reason":"invalid door identity"}',
    ]
    assert controller.get_door_player_passed(EntityRef("missing", 1)) is None


def test_get_door_player_passed_rejects_identity_mismatch(
        controller, fake_console):
    fake_console.responses = [
        '{"hit":true,"targetname":"other_door","entity_index":99,'
        '"player_passed":true}',
    ]
    with pytest.raises(RuntimeError) as excinfo:
        controller.get_door_player_passed(EntityRef("exit_door_1", 12))
    assert str(excinfo.value) == "door player_passed response identity mismatch"


def test_pickup_cube_succeeds_immediately_when_target_already_held(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "prop_weighted_cube",
            "name": "cube-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("cube", targetname="cube-1", entity_index=7),
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args, **_kwargs: pytest.fail(
            "already holding the target must not walk or aim"
        ),
    )

    result = grounded_controller.pickup_cube(
        EntityRef(targetname="cube-1", entity_index=7))

    assert result.ok
    assert not result.rejected
    assert result.reason == "the selected cube is already held"
    assert fake_control.calls == []


def test_pickup_cube_is_rejected_while_holding_another_object(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "prop_weighted_cube",
            "name": "cube-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("turret"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args, **_kwargs: pytest.fail(
            "a rejected pickup must not walk toward the target"
        ),
    )

    result = grounded_controller.pickup_cube(
        EntityRef(targetname="cube-1", entity_index=7))

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        "cannot pick up the selected cube while already holding a turret"
    )
    assert fake_control.calls == []


def test_pickup_cube_is_rejected_while_holding_a_different_cube(
        grounded_controller, fake_control, monkeypatch):
    # The target is cube-1 while cube-2 is held: same kind, different
    # entity -- another rejected pickup, naming the other cube.
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "prop_weighted_cube",
            "name": "cube-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("cube", targetname="cube-2", entity_index=8),
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args, **_kwargs: pytest.fail(
            "a rejected pickup must not walk toward the target"
        ),
    )

    result = grounded_controller.pickup_cube(
        EntityRef(targetname="cube-1", entity_index=7))

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        "cannot pick up the selected cube while already holding another cube"
    )
    assert fake_control.calls == []


def test_pickup_turret_succeeds_immediately_when_target_already_held(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "npc_portal_turret_floor",
            "name": "turret-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("turret", targetname="turret-1", entity_index=50),
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args, **_kwargs: pytest.fail(
            "already holding the target must not walk or aim"
        ),
    )

    result = grounded_controller.pickup_turret(
        EntityRef(targetname="turret-1", entity_index=50))

    assert result.ok
    assert result.reason == "the selected turret is already held"
    assert fake_control.calls == []


def test_pickup_turret_is_rejected_while_holding_a_cube(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "npc_portal_turret_floor",
            "name": "turret-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("cube"),
    )

    result = grounded_controller.pickup_turret(
        EntityRef(targetname="turret-1", entity_index=50))

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        "cannot pick up the selected turret while already holding a cube"
    )
    assert fake_control.calls == []


def test_pickup_turret_is_rejected_while_holding_a_different_turret(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller,
        "_extract_json",
        lambda _output: {
            "hit": True,
            "classname": "npc_portal_turret_floor",
            "name": "turret-1",
        },
    )
    monkeypatch.setattr(
        grounded_controller,
        "get_held_entity",
        lambda: _held("turret", targetname="turret-2", entity_index=51),
    )

    result = grounded_controller.pickup_turret(
        EntityRef(targetname="turret-1", entity_index=50))

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        "cannot pick up the selected turret while already holding "
        "another turret"
    )
    assert fake_control.calls == []


@pytest.mark.parametrize(
    ("held_factory", "reason"),
    [
        (lambda: None, "cannot place a cube: nothing is held"),
        (lambda: _held("turret"),
         "cannot place a cube: a turret is held, not a cube"),
    ],
)
def test_place_cube_on_button_is_rejected_by_the_held_state(
        grounded_controller, fake_control, monkeypatch, held_factory, reason):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", held_factory)
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args, **_kwargs: pytest.fail(
            "a rejected placement must not approach the button"
        ),
    )

    result = grounded_controller.place_cube_on_button(
        EntityRef(targetname="button_a", entity_index=3))

    assert not result.ok
    assert result.rejected
    assert result.reason == reason
    assert fake_control.calls == []


@pytest.mark.parametrize("held_kind", ["cube", "turret", "monster box"])
def test_fire_portal_is_rejected_while_holding(
        controller, fake_control, monkeypatch, held_kind):
    monkeypatch.setattr(
        controller, "get_held_entity", lambda: _held(held_kind))

    result = controller.fire_portal("blue")

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        f"cannot fire a portal while holding a {held_kind}")
    assert fake_control.calls == []


def test_fire_portal_at_reports_a_failed_aim(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: None)
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_image_point",
        lambda *_args, **_kwargs: ControlResult(False, "aim_at timed out"),
    )

    result = grounded_controller.fire_portal_at(
        (0.5, 0.5), "blue")

    assert not result.ok
    assert not result.rejected
    assert result.reason == (
        "fire_portal_at aim failed: aim_at timed out")
    assert fake_control.calls == []


@pytest.mark.parametrize("held_kind", ["cube", "turret"])
def test_fire_portal_at_is_rejected_while_holding(
        grounded_controller, fake_control, monkeypatch, held_kind):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: _held(held_kind))
    for aim_name in ("aim_at", "aim_at_image_point"):
        monkeypatch.setattr(
            grounded_controller,
            aim_name,
            lambda *_args, **_kwargs: pytest.fail(
                "a rejected shot must not aim"
            ),
        )

    result = grounded_controller.fire_portal_at(
        (0.5, 0.5), "orange")

    assert not result.ok
    assert result.rejected
    assert result.reason == (
        f"cannot fire a portal while holding a {held_kind}")
    assert fake_control.calls == []


def test_extended_portal_shot_dispatch_aims_the_frozen_decision_frame_ray(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: None)
    aimed = []
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, *, config=None: aimed.append(tuple(point))
        or ControlResult(True, "view aligned"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_image_point",
        lambda *_args, **_kwargs: pytest.fail(
            "a frozen decision-frame ray aims at its world point directly"),
    )
    shots = []
    monkeypatch.setattr(
        fake_control, "shoot_left",
        lambda: shots.append("left"), raising=False)
    monkeypatch.setattr(
        fake_control, "shoot_right",
        lambda: shots.append("right"), raising=False)
    action = Action(
        "fire_portal_at",
        {"image_xy": [0.5, 0.5], "portal_color": "blue"})
    resolved = ResolvedAction(action=action, world_target=(1.0, 2.0, 3.0))

    result = dispatch_grounded(action, grounded_controller, resolved=resolved)

    assert result.ok
    assert aimed == [(1.0, 2.0, 3.0)]
    assert shots == ["left"]


def test_extended_portal_shot_dispatch_aims_the_live_view_without_a_plan(
        grounded_controller, fake_control, monkeypatch):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: None)
    aimed = []
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_image_point",
        lambda image_xy, *, config=None: aimed.append(tuple(image_xy))
        or ControlResult(True, "aimed at image point"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda *_args, **_kwargs: pytest.fail(
            "without a frozen ray the shot aims from the live view"),
    )
    shots = []
    monkeypatch.setattr(
        fake_control, "shoot_left",
        lambda: shots.append("left"), raising=False)
    monkeypatch.setattr(
        fake_control, "shoot_right",
        lambda: shots.append("right"), raising=False)
    action = Action(
        "fire_portal_at",
        {"image_xy": [0.25, 0.75], "portal_color": "orange"})

    result = dispatch_grounded(action, grounded_controller)

    assert result.ok
    assert aimed == [(0.25, 0.75)]
    assert shots == ["right"]


@pytest.mark.parametrize(
    ("held_factory", "reason"),
    [
        (lambda: None, "no turret is held to drop from height"),
        (lambda: _held("cube"), "a cube is held, not a turret"),
    ],
)
def test_drop_turret_from_height_is_rejected_by_the_held_state(
        grounded_controller, fake_control, monkeypatch, held_factory, reason):
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", held_factory)
    monkeypatch.setattr(
        grounded_controller,
        "look_up",
        lambda **_kwargs: pytest.fail(
            "a rejected kill must not move the view"
        ),
    )

    result = grounded_controller.drop_turret_from_height()

    assert not result.ok
    assert result.rejected
    assert result.reason == reason
    assert fake_control.calls == []


def test_drop_turret_from_height_looks_up_drops_and_levels(
    grounded_controller,
    monkeypatch,
):
    from pbench.control import ControlResult

    calls = []
    config = ControlConfig(instant_action_post_delay_s=0.0)
    monkeypatch.setattr(
        grounded_controller, "get_held_entity",
        lambda: _held("turret"))
    monkeypatch.setattr(
        grounded_controller, "look_up",
        lambda **_kwargs: calls.append("look_up")
        or ControlResult(True, "looking up"))
    monkeypatch.setattr(
        grounded_controller, "level_view",
        lambda **_kwargs: calls.append("level_view")
        or ControlResult(True, "pitch leveled"))
    monkeypatch.setattr(
        grounded_controller, "input_controller",
        SimpleNamespace(interact=lambda: calls.append("interact")))

    result = grounded_controller.drop_turret_from_height(config=config)

    assert result.ok
    assert result.reason == "attempted to drop picked turret from height"
    assert calls == ["look_up", "interact", "level_view"]


def test_place_cube_on_button_uses_cube_alignment_instead_of_player_retreat(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    center = (0.0, 0.0, 8.0)
    poses = iter(
        [
            PlayerPose(
                origin=(20.0, 0.0, 0.0),
                angles=(0.0, 180.0, 0.0),
                eye_position=(20.0, 0.0, 64.0),
                eye_angles=(0.0, 180.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(64.0, 0.0, 0.0),
                angles=(0.0, 180.0, 0.0),
                eye_position=(64.0, 0.0, 64.0),
                eye_angles=(0.0, 180.0, 0.0),
                raw={},
            ),
        ]
    )
    move_calls = []
    action_order = []
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: _held("cube"))
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: center)
    monkeypatch.setattr(grounded_controller, "read_pose", lambda: next(poses))
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_entity",
        lambda button, **kwargs: action_order.append(("face", button, kwargs))
        or ControlResult(True, "facing at level pitch"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda *_args, **_kwargs: pytest.fail(
            "move_to must not turn around when the player is too close"
        ),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, **kwargs: action_order.append(("aim", point, kwargs))
        or ControlResult(True, "aimed"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **kwargs: action_order.append(("level", kwargs))
        or ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        fake_control,
        "interact",
        lambda: action_order.append(("interact",)),
        raising=False,
    )

    monkeypatch.setattr("pbench.control.grounded_control.placement._face_button_axis", lambda *a: ControlResult(True))
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._align_held_cube",
        lambda *_args: ControlResult(True, "cube aligned", 5.0),
    )
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._wait_for_cube_release",
        lambda *_args: True,
    )

    result = grounded_controller.place_cube_on_button(
        {
            "targetname": "button-1",
                "entity_index": 30,
            "classname": "prop_floor_button",
        },
        min_interact_distance=48.0,
        placement_player_approach_distance_units=80.0,
        config=ControlConfig(instant_action_post_delay_s=0.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(5.0)
    assert move_calls == []
    assert [action[0] for action in action_order] == [
        "level",
        "interact",
    ]


def test_place_cube_on_button_coarsely_approaches_before_cube_alignment(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    center = (0.0, 0.0, 8.0)
    poses = iter(
        [
            PlayerPose(
                origin=(150.0, 0.0, 0.0),
                angles=(0.0, 180.0, 0.0),
                eye_position=(150.0, 0.0, 64.0),
                eye_angles=(0.0, 180.0, 0.0),
                raw={},
            ),
            PlayerPose(
                origin=(90.0, 0.0, 0.0),
                angles=(0.0, 180.0, 0.0),
                eye_position=(90.0, 0.0, 64.0),
                eye_angles=(0.0, 180.0, 0.0),
                raw={},
            ),
        ]
    )
    action_order = []
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: _held("cube"))
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: center)
    monkeypatch.setattr(grounded_controller, "read_pose", lambda: next(poses))
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda point, **kwargs: action_order.append(("coarse", point, kwargs))
        or ControlResult(True, "inside broad region", 90.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_entity",
        lambda button, **kwargs: action_order.append(("face", button, kwargs))
        or ControlResult(True, "facing at level pitch"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **kwargs: action_order.append(("level", kwargs))
        or ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, **kwargs: action_order.append(("aim", point, kwargs))
        or ControlResult(True, "aimed"),
    )
    monkeypatch.setattr(
        fake_control,
        "interact",
        lambda: action_order.append(("interact",)),
        raising=False,
    )

    monkeypatch.setattr("pbench.control.grounded_control.placement._face_button_axis", lambda *a: ControlResult(True))
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._align_held_cube",
        lambda *_args: ControlResult(True, "cube aligned", 5.0),
    )
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._wait_for_cube_release",
        lambda *_args: True,
    )

    result = grounded_controller.place_cube_on_button(
        EntityRef(entity_index=30),
        min_interact_distance=48.0,
        placement_player_approach_distance_units=96.0,
        aim_height_offset=32.0,
        config=ControlConfig(instant_action_post_delay_s=0.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(5.0)
    assert [action[0] for action in action_order] == [
        "level",
        "coarse",
        "interact",
    ]
    assert action_order[1][1] == center
    assert action_order[1][2]["terminal_condition"].tolerance == pytest.approx(96.0)


def test_cube_button_does_not_aim_down_inside_approach_interval(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    center = (0.0, 0.0, 8.0)
    pose = PlayerPose(
        origin=(60.0, 0.0, 0.0),
        angles=(0.0, 180.0, 0.0),
        eye_position=(60.0, 0.0, 64.0),
        eye_angles=(0.0, 180.0, 0.0),
        raw={},
    )
    face_calls = []
    aim_calls = []
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: _held("cube"))
    monkeypatch.setattr(grounded_controller, "get_center", lambda *_args: center)
    monkeypatch.setattr(grounded_controller, "read_pose", lambda: pose)
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda *_args, **_kwargs: pytest.fail(
            "move_to must not run inside the placement interval"
        ),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at_entity",
        lambda button, **kwargs: face_calls.append((button, kwargs))
        or ControlResult(True, "facing at level pitch"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "level_view",
        lambda **_kwargs: ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda point, **kwargs: aim_calls.append((point, kwargs))
        or ControlResult(True, "aimed"),
    )
    monkeypatch.setattr(
        fake_control,
        "interact",
        lambda: fake_control.calls.append(("interact",)),
        raising=False,
    )

    monkeypatch.setattr("pbench.control.grounded_control.placement._face_button_axis", lambda *a: ControlResult(True))
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._align_held_cube",
        lambda *_args: ControlResult(True, "cube aligned", 5.0),
    )
    monkeypatch.setattr(
        "pbench.control.grounded_control.placement._wait_for_cube_release",
        lambda *_args: True,
    )

    result = grounded_controller.place_cube_on_button(
        {
            "targetname": None,
                "entity_index": 30,
            "classname": "prop_floor_cube_button",
        },
        min_interact_distance=48.0,
        placement_player_approach_distance_units=80.0,
        config=ControlConfig(instant_action_post_delay_s=0.0),
    )

    assert result.ok
    assert result.final_distance == pytest.approx(5.0)
    assert face_calls == []
    assert aim_calls == []
    assert [call[0] for call in fake_control.calls] == ["interact"]


def test_place_cube_on_button_stops_when_move_to_fails(
    grounded_controller,
    fake_control,
    monkeypatch,
):
    from pbench.control import ControlResult

    monkeypatch.setattr(
        grounded_controller, "level_view",
        lambda **_kwargs: ControlResult(True, "leveled"),
    )
    monkeypatch.setattr(
        grounded_controller, "get_held_entity", lambda: _held("cube"))
    monkeypatch.setattr(
        grounded_controller,
        "get_center",
        lambda *_args: (160.0, 40.0, 8.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "read_pose",
        lambda: PlayerPose(
            origin=(0.0, 0.0, 0.0),
            angles=(0.0, 0.0, 0.0),
            eye_position=(0.0, 0.0, 64.0),
            eye_angles=(0.0, 0.0, 0.0),
            raw={},
        ),
    )
    monkeypatch.setattr(
        grounded_controller,
        "move_to",
        lambda *_args, **_kwargs: ControlResult(False, "timed out", 90.0),
    )
    monkeypatch.setattr(
        grounded_controller,
        "aim_at",
        lambda *_args, **_kwargs: pytest.fail(
            "aim_at must not run after move_to failure"
        ),
    )

    result = grounded_controller.place_cube_on_button(
        EntityRef(entity_index=30),
        aim_height_offset=32.0,
    )

    assert not result.ok
    assert "move_to failed: timed out" in result.reason
    assert result.final_distance == pytest.approx(90.0)
    assert fake_control.calls == []


def test_move_to_image_point_uses_region_move_and_reports_world_positions(
    controller,
    monkeypatch,
    capsys,
):
    from pbench.control import ControlResult
    monkeypatch.setattr(controller, "level_view", lambda **kw: ControlResult(True))

    target = (100.0, 50.0, 20.0)
    final_origin = (70.0, 50.0, 0.0)
    move_calls = []
    monkeypatch.setattr(
        controller,
        "movement_target_from_image_point",
        lambda _image_xy: MovementTarget(target),
    )
    monkeypatch.setattr(
        controller,
        "face_point",
        lambda *_args, **_kwargs: pytest.fail(
            "move_to_image_point must steer inside the walker, not face first"),
    )
    monkeypatch.setattr(
        controller,
        "move_to",
        lambda point, **kwargs: move_calls.append((point, kwargs))
        or ControlResult(True, "region reached", 30.0),
    )
    monkeypatch.setattr(
        controller,
        "read_pose",
        lambda: PlayerPose(
            origin=final_origin,
            angles=(0.0, 0.0, 0.0),
            eye_position=(70.0, 50.0, 64.0),
            eye_angles=(0.0, 0.0, 0.0),
            raw={},
        ),
    )

    result = controller.move_to_image_point(
        (0.25, 0.75),
        tolerance=48.0,
        timeout_s=9.0,
    )

    assert result.ok
    assert result.final_distance == pytest.approx(30.0)
    assert move_calls[0][0] == target
    assert move_calls[0][1]["terminal_condition"].tolerance == 48.0
    assert move_calls[0][1]["timeout_s"] == 9.0
    output = capsys.readouterr().out
    assert "selected_image_point=(0.250000, 0.750000)" in output
    assert "target_world=(100.0, 50.0, 20.0)" in output
    assert "final_world=(70.0, 50.0, 0.0)" in output
    assert "final_xy_distance=30.000" in output
    assert "final_world_distance=36.056" in output


def test_aim_at_image_point_uses_scene_hit(controller, monkeypatch):
    calls = []
    monkeypatch.setattr(controller, "world_point_from_image_point",
                        lambda xy: calls.append(("ray", tuple(xy))) or (110.0, -30.0, 80.0))
    monkeypatch.setattr(controller, "aim_at",
                        lambda point, **kw: calls.append(("aim", point, kw)) or ControlResult(True))
    config = ControlConfig()
    assert controller.aim_at_image_point((0.75, 0.0), config=config).ok
    assert calls == [("ray", (0.75, 0.0)), ("aim", (110.0, -30.0, 80.0), {"config": config})]


def test_aim_at_image_point_no_hit_does_not_aim(controller, monkeypatch):
    def no_hit(xy):
        raise RuntimeError("image-point ray cast failed: no surface")
    monkeypatch.setattr(controller, "world_point_from_image_point", no_hit)
    monkeypatch.setattr(controller, "aim_at", lambda *a, **k: pytest.fail("must not aim"))
    result = controller.aim_at_image_point((0.5, 0.5))
    assert not result.ok
    assert "no surface" in result.reason


def test_hold_movement_key_releases_after_sleep_failure(grounded_controller, fake_control, monkeypatch):
    def fail_sleep(_duration):
        raise RuntimeError("interrupted")

    monkeypatch.setattr("pbench.control.grounded_control.movement.execution_sleep", fail_sleep)
    with pytest.raises(RuntimeError, match="interrupted"):
        grounded_controller._hold_movement_key("w", 0.1)
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w",
        "end_moving_w",
    ]


@pytest.mark.parametrize("seconds", [0, 1.25])
def test_wait_sleeps_without_changing_input(controller, fake_control, monkeypatch, seconds):
    sleeps = []
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", sleeps.append)
    controller.crouch()
    before = list(fake_control.calls)
    assert controller.wait(seconds) == ControlResult(True, f"waited for {seconds:.3f}s")
    assert sleeps == ([seconds] if seconds else [])
    assert fake_control.calls == before
    assert controller._crouch_mode_active


@pytest.mark.parametrize("seconds", [True, "1", None, -1, math.inf, math.nan, 10 ** 1000])
def test_wait_rejects_invalid_duration_without_sleep(controller, monkeypatch, seconds):
    sleeps = []
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", sleeps.append)
    with pytest.raises((TypeError, ValueError)):
        controller.wait(seconds)
    assert sleeps == []


def test_aim_at_entity_aims_at_the_geometric_center_without_leveling(
    controller, monkeypatch,
):
    from pbench.control import ControlResult

    center = (120.0, 80.0, 8.0)
    aimed = []
    monkeypatch.setattr(
        controller,
        "get_center",
        lambda targetname, entity_index: center,
    )
    monkeypatch.setattr(
        controller,
        "level_view",
        lambda **_kwargs: pytest.fail("aim_at_entity must not level pitch"),
    )
    monkeypatch.setattr(
        controller,
        "aim_at",
        lambda point, **_kwargs: aimed.append(point)
        or ControlResult(True, "view aligned"),
    )

    result = controller.aim_at_entity(
        {"targetname": "cube-7", "entity_index": 77})

    assert result.ok
    assert aimed == [center]


@pytest.mark.parametrize("target,yaw,keys", [
    ((200, 0, 0), 0, {"w"}),
    ((-200, 0, 0), 0, {"s"}),
    ((0, 200, 0), 0, {"a"}),
    ((0, -200, 0), 0, {"d"}),
    ((200, 200, 0), 0, {"w", "a"}),
    ((200, -200, 0), 0, {"w", "d"}),
    ((-200, 200, 0), 0, {"s", "a"}),
    ((-200, -200, 0), 0, {"s", "d"}),
    ((200, 0, 0), 90, {"d"}),
    ((0, 200, 0), 90, {"w"}),
    ((200, 0, 0), 180, {"s"}),
    ((200, 0, 0), -90, {"a"}),
])
def test_align_pose_uses_cardinal_and_diagonal_wasd(
    controller, fake_control, monkeypatch, target, yaw, keys,
):
    poses = iter(SimpleNamespace(origin=point, eye_angles=(65, yaw, 0))
                 for point in [(0, 0, 0), target, target])
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _: None)
    result = controller.align_pose(target, terminal_condition=NearPoint(target, 1),
                                   yaw_deg=yaw, pitch_deg=65, config=ControlConfig(move_tap_interval=0))
    assert result.ok
    calls = [call[0] for call in fake_control.calls]
    assert set(calls) == {f"{operation}_moving_{key}"
                          for key in keys for operation in ("start", "end")}
    assert len(calls) == 2 * len(keys)


@pytest.mark.parametrize("outcome", ["abort", "timeout", "stalled", "pose_error"])
def test_align_pose_releases_input_on_failure(
    controller, fake_control, monkeypatch, outcome,
):
    from pbench.control.controller import movement
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(movement.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(movement.time, "sleep",
                        lambda dt: setattr(clock, "now", clock.now + dt))
    def pose(**kwargs):
        if outcome == "pose_error" and clock.now > 0:
            raise RuntimeError("pose unavailable")
        return SimpleNamespace(origin=(0, 0, 0), eye_angles=(0, 0, 0))
    monkeypatch.setattr(controller, "read_pose", pose)
    def run():
        return controller.align_pose(
            (0, 200, 0), terminal_condition=NearPoint((0, 200, 0), 1),
            yaw_deg=0, timeout_s=0.1 if outcome == "timeout" else 5,
            config=ControlConfig(move_query_interval_far_s=0.1,
                                 move_no_progress_timeout_s=0.2),
            should_abort=lambda: "player died" if outcome == "abort" and clock.now > 0 else None)
    if outcome == "pose_error":
        with pytest.raises(RuntimeError, match="pose unavailable"):
            run()
    else:
        result = run()
        assert not result.ok
        assert {"abort": "player died", "timeout": "timed out",
                "stalled": "no progress"}[outcome] in result.reason
    calls = [call[0] for call in fake_control.calls]
    assert calls[0] == "start_moving_a"
    assert calls[-1] == "end_moving_a"
    assert "move_mouse" not in calls


def test_align_pose_moves_and_turns_in_the_same_control_cycle(
    controller, fake_control, monkeypatch,
):
    from pbench.control.controller import movement
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(movement.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(movement.time, "sleep",
                        lambda dt: setattr(clock, "now", clock.now + dt))
    poses = iter(SimpleNamespace(origin=point, eye_angles=(0, yaw, 0)) for point, yaw in [
        ((0, 0, 0), 0), ((30, 30, 0), 45),
        ((200, 200, 0), 90), ((200, 200, 0), 90)])
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs: next(poses))
    result = controller.align_pose((200, 200, 0), yaw_deg=90,
                                   config=ControlConfig(move_tap_interval=0))
    assert result.ok
    calls = [call[0] for call in fake_control.calls]
    assert calls.index("start_moving_w") < calls.index("move_mouse")
    assert calls.index("start_moving_a") < calls.index("move_mouse")
    mouse_calls = [call for call in fake_control.calls if call[0] == "move_mouse"]
    assert mouse_calls
    common_tick_budget = controller.config.view_max_step_deg / round(
        controller.config.view_query_interval_s * controller.config.tick_hz)
    assert all(abs(call[1]) * controller.config.mouse_degrees_per_unit
               <= common_tick_budget + controller.config.mouse_degrees_per_unit
               for call in mouse_calls)


def test_align_pose_rechecks_position_after_releasing_keys(
    controller, fake_control, monkeypatch,
):
    poses = iter(SimpleNamespace(origin=(x, 0, 0), eye_angles=(0, 0, 0))
                 for x in [0, 200, 180, 200, 200])
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _: None)
    assert controller.align_pose((200, 0, 0), yaw_deg=0, tolerance=1,
                                 config=ControlConfig(move_tap_interval=0)).ok
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w", "end_moving_w", "start_moving_w", "end_moving_w"]


def test_align_pose_pose_guard_runs_before_input(controller, fake_control, monkeypatch):
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs:
                        SimpleNamespace(origin=(20000, 0, 0), eye_angles=(0, 0, 0)))
    result = controller.align_pose((0, 0, 0), yaw_deg=90,
                                   pose_guard=lambda pose: "coordinate jump")
    assert not result.ok and result.requires_observation
    assert fake_control.calls == []


def test_align_pose_face_point_recomputes_yaw_as_position_changes(
    controller, fake_control, monkeypatch,
):
    poses = iter(SimpleNamespace(origin=p, eye_angles=(0, yaw, 0)) for p, yaw in [
        ((100, 0, 0), 180), ((100, 100, 0), 180),
        ((100, 100, 0), -135), ((100, 100, 0), -135)])
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs: next(poses))
    monkeypatch.setattr("pbench.control.controller.game.time.sleep", lambda _: None)
    assert controller.align_pose((100, 100, 0), face_point=(0, 0, 0),
                                 config=ControlConfig(move_tap_interval=0)).ok
    assert any(call[0] == "move_mouse" for call in fake_control.calls)


def test_align_pose_releases_partially_delivered_keydown(
    controller, fake_control, monkeypatch,
):
    monkeypatch.setattr(controller, "read_pose", lambda **kwargs:
                        SimpleNamespace(origin=(0, 0, 0), eye_angles=(0, 0, 0)))
    def failed_keydown():
        fake_control.calls.append(("partial_keydown",))
        raise OSError("input delivery failed")
    monkeypatch.setattr(controller.input_controller, "start_moving_a", failed_keydown)
    with pytest.raises(OSError, match="input delivery failed"):
        controller.align_pose((0, 100, 0), yaw_deg=0)
    assert [call[0] for call in fake_control.calls] == ["partial_keydown", "end_moving_a"]
