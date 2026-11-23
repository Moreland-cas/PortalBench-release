from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

import pbench.control as control
from pbench.control import EGOCENTRIC_ACTION_SPECS
from pbench.control.grounded_control import GROUNDED_ACTION_SPECS, GroundedController
from pbench.control import (
    ControlConfig,
    ControlResult,
    InstanceProjectionResult,
    InstanceRef,
    GameController,
    ProjectedInstance,
)


def test_public_exports_are_deliberate_and_private_names_are_not_exported():
    expected = {
        "GameController",
        "ControlConfig",
        "ControlResult",
        "PlayerPose",
        "EntityRef",
        "InstanceRef",
        "ProjectedInstance",
        "InstanceProjectionResult",
    }

    assert expected <= set(control.__all__)
    assert all(not name.startswith("_") for name in control.__all__)


def test_core_helpers_do_not_expand_agent_catalog():
    assert hasattr(GameController, "navigate_to_world_target")
    assert "navigate_to_world_target" not in {spec.name for spec in EGOCENTRIC_ACTION_SPECS}
    assert callable(GameController.align_pose)
    assert "align_pose" not in {spec.name for spec in EGOCENTRIC_ACTION_SPECS + GROUNDED_ACTION_SPECS}


def test_action_catalogs_are_unique_and_backed_where_claimed():

    atomic = [spec.name for spec in EGOCENTRIC_ACTION_SPECS]
    extended = [spec.name for spec in GROUNDED_ACTION_SPECS]
    # Dispatch-level atoms with no skill function of their own.
    dispatch_level = {"move_for_duration", "press_button", "pick_up", "drop",
                      "fire_portal"}

    assert len(atomic) == len(set(atomic))
    assert len(extended) == len(set(extended))
    assert not set(atomic) & set(extended)
    # Atomic specs are core controller methods (or dispatch-level); extended
    # specs are extended skill functions, except move_to which stays a core
    # skill the atomic navigate walker runs on.
    for spec in EGOCENTRIC_ACTION_SPECS:
        if spec.name in dispatch_level:
            continue
        assert callable(getattr(GameController, spec.name)), spec.name
    for spec in GROUNDED_ACTION_SPECS:
        assert callable(getattr(GameController if spec.name in {"move_to_image_point", "aim_at_entity", "aim_at_image_point"} else GroundedController, spec.name)), spec.name


def test_selected_object_actions_accept_frame_object_index():

    for name in (
        "aim_at_entity",
        "approach_and_pick_up",
        "place_cube_on_button",
        "step_on_floor_button",
        "step_on_faith_plate",
        "approach_and_press_button",
        "climb_stairs",
        "traverse_door",
        "enter_funnel",
    ):
        skill = (getattr(GameController, name, None)
                 if hasattr(GameController, name)
                 else getattr(GroundedController, name, None))
        assert skill is not None, name
        assert "bbox_label" in inspect.signature(skill).parameters


def test_floor_button_action_names_are_explicit():

    assert hasattr(GroundedController, "step_on_floor_button")
    assert not hasattr(GroundedController, "step_on_nearest_floor_button")
    assert not hasattr(GroundedController, "step_on_nearest_button")


def test_hold_supersedes_move_forward_for_the_agent():
    hold = next(item for item in EGOCENTRIC_ACTION_SPECS if item.name == "move_for_duration")
    assert [argument.name for argument in hold.arguments] == ["keys", "seconds"]
    assert "move_forward" not in {spec.name for spec in GROUNDED_ACTION_SPECS}
    assert "move_forward" not in {spec.name for spec in EGOCENTRIC_ACTION_SPECS}
    assert not hasattr(GroundedController, "move_forward")


def test_wait_is_an_atomic_action_with_seconds():
    from pbench.control.actions import get_action_catalog

    assert list(inspect.signature(GameController.wait).parameters) == ["self", "seconds"]
    action = next(item for item in get_action_catalog() if item["name"] == "wait")
    assert set(action["arguments"]) == {"seconds"}
    assert "execute_input_sequence" not in {
        item["name"] for item in get_action_catalog()
    }


def test_instance_projection_types_use_targetname():
    ref = InstanceRef(7, "prop_weighted_cube", targetname="cube-1")
    projected = ProjectedInstance(
        instance_id=7,
        targetname="cube-1",
        classname="prop_weighted_cube",
        entity_index=7,
        segments=(),
    )
    result = InstanceProjectionResult(
        instances=(projected,),
        instance_id_to_targetname={7: "cube-1"},
    )

    assert ref.targetname == "cube-1"
    assert projected.targetname == "cube-1"
    assert result.instance_id_to_targetname == {7: "cube-1"}


def test_removed_target_name_is_rejected():
    with pytest.raises(TypeError):
        InstanceRef(
            7,
            "prop_weighted_cube",
            target_name="cube-a",
            targetname="cube-b",
        )
    from pbench.control import EntityRef
    for value in ({"target_name": "cube-a"}, {"target_name": "cube-a", "entity_index": 7}):
        with pytest.raises(ValueError, match="targetname"):
            EntityRef.from_value(value)
    with pytest.raises(TypeError):
        ProjectedInstance(instance_id=7, target_name="cube-a")
    with pytest.raises(TypeError):
        InstanceProjectionResult(instances=(), instance_id_to_target_name={})


def test_map_loader_rejects_removed_identity_field():
    from pbench.maps.core.map_spec import normalize_map_spec
    with pytest.raises(ValueError, match="targetname"):
        normalize_map_spec({"entities": {"cube": {"target_name": "cube-a"}}}, map_id="test")


def test_fire_portal_at_uses_public_core_operations():
    config = ControlConfig(instant_action_post_delay_s=0)
    controller = GroundedController(GameController(
        object(), object(), config=config, ensure_vscript=False))
    controller.get_held_entity = lambda: None
    calls = []
    controller.aim_at_image_point = lambda image_xy, *, config=None: (
        calls.append(("aim", tuple(image_xy), config))
        or ControlResult(True, "aimed at image point")
    )
    controller.input_controller = SimpleNamespace(
        shoot_left=lambda: calls.append(("left",)),
        shoot_right=lambda: calls.append(("right",)),
    )

    result = controller.fire_portal_at(
        (0.25, 0.75),
        "blue",
        config=config,
    )

    assert result == ControlResult(True, "attempted to fire blue portal")
    assert calls == [
        ("aim", (0.25, 0.75), config),
        ("left",),
    ]


def test_fire_portal_at_aims_the_camera_ray_not_the_scene():
    controller = GroundedController(GameController(
        object(), object(),
        config=ControlConfig(instant_action_post_delay_s=0),
        ensure_vscript=False,
    ))
    controller.get_held_entity = lambda: None
    controller.world_point_from_image_point = lambda _image_xy: pytest.fail(
        "the portal shot must not ray-cast the scene"
    )
    controller.aim_at_image_point = (
        lambda _image_xy, *, config=None: ControlResult(True, "aimed")
    )
    controller.input_controller = SimpleNamespace(
        shoot_left=lambda: None, shoot_right=lambda: None)

    # An image point over open sky still fires: the aim is direction-only.
    assert controller.fire_portal_at((0.5, 0.01), "orange").ok


def test_fire_portal_at_honors_the_frozen_world_target():
    controller = GroundedController(GameController(
        object(), object(),
        config=ControlConfig(instant_action_post_delay_s=0),
        ensure_vscript=False,
    ))
    controller.get_held_entity = lambda: None
    calls = []
    controller.aim_at = lambda point, *, config=None: (
        calls.append(("aim_at", tuple(point))) or ControlResult(True)
    )
    controller.aim_at_image_point = lambda _image_xy, *, config=None: (
        pytest.fail("a frozen decision-frame ray aims at its world point")
    )
    controller.input_controller = SimpleNamespace(
        shoot_left=lambda: calls.append(("left",)),
        shoot_right=lambda: calls.append(("right",)),
    )

    result = controller.fire_portal_at(
        (0.25, 0.75), "blue", world_target=(1.0, 2.0, 3.0))

    assert result.ok
    assert calls == [("aim_at", (1.0, 2.0, 3.0)), ("left",)]
