from tests.support.perception import batch, box, entity, plane, volume, ObservationConsole
import copy
import json
import re
from itertools import product
from pathlib import Path

import pytest

from pbench.control.perception.projection import Camera, world_corners, compact_world_bbox
from pbench.control import SUPPORTED_INSTANCE_CLASSNAMES
from pbench.maps.core.entity_policy import VOLATILE_CLASSES, geometry_policy
from pbench.maps.core.map_spec import normalize_map_spec


@pytest.mark.parametrize("half_axes", [
    [[10, 0, 0], [0, 20, 0], [0, 0, 30]],
    [[6, 8, 0], [-16, 12, 0], [0, 0, 30]],
    [[6, 8, 0], [-16, 12, 0], [0, 0, 0.001]],
])
def test_compact_bbox_reconstructs_rotated_and_thin_boxes(half_axes):
    center = [100, -25, 50]
    corners = [[center[i] + sum(signs[j] * half_axes[j][i] for j in range(3))
                for i in range(3)] for signs in product((-1, 1), repeat=3)]
    compact = compact_world_bbox(corners)
    assert compact == {"center": center, "half_axes": half_axes}
    reconstructed = [[compact["center"][i] + sum(
        signs[j] * compact["half_axes"][j][i] for j in range(3))
        for i in range(3)] for signs in product((-1, 1), repeat=3)]
    for actual, expected in zip(reconstructed, corners):
        assert actual == pytest.approx(expected, abs=0.002)


def test_static_warm_query_omits_geometry_and_preserves_output(observation):
    controller, console = observation
    cold = controller.get_scene_perception((640, 360))
    assert cold["head_pose"] == {"position": [0, 0, 0], "forward": [1, 0, 0], "up": [0, 0, 1]}
    assert cold["horizontal_fov_degrees"] == pytest.approx(90)
    assert cold["vertical_fov_degrees"] == pytest.approx(58.715507)
    assert cold["objects"][0]["bbox_3d"] == compact_world_bbox(box())
    warm = controller.get_scene_perception((640, 360))
    assert warm["objects"] == cold["objects"]
    assert len(warm["objects"]) == 1
    assert controller.perception.metrics["static_cache_hits"] == 1
    assert controller.perception.metrics["geometry_updates"] == 0
    assert [args[3] for method, args in console.commands if method == "Read"] == [0, 1]
    assert controller.resolve_bbox_label(1).entity_index == 42
    warm["objects"].clear()
    assert len(controller.perception._latest_segmentation["objects"]) == 1


@pytest.mark.parametrize("method", ["get_perception", "get_scene_perception"])
def test_repeated_perception_preserves_geometry_with_new_snapshot_id(observation, method):
    controller, _console = observation
    first = getattr(controller, method)((640, 360))
    second = getattr(controller, method)((640, 360))
    assert first["objects"] == second["objects"]
    assert first["head_pose"] == second["head_pose"]
    assert first["snapshot_id"] != second["snapshot_id"]


def test_union_axis_aligned_corners_enumerates_the_product_order():
    from pbench.control.perception.queries import _union_axis_aligned_corners
    corners = _union_axis_aligned_corners([(0, 0, 0), (10, 20, 30)])
    assert corners == tuple(product((0, 10), (0, 20), (0, 30)))


def test_merge_same_name_hazard_groups_collapses_to_smallest_index():
    from pbench.control.perception.queries import (
        _merge_same_name_hazard_groups, _union_axis_aligned_corners,
    )
    box_a = _union_axis_aligned_corners([(0, 0, 0), (10, 64, 130)])
    box_b = _union_axis_aligned_corners([(0, 0, 64), (10, 64, 194)])
    entities = {
        9: ("trigger_portal_cleanser", "barrierhazard1_brush", box_b, False, "", None),
        4: ("trigger_portal_cleanser", "barrierhazard1_brush", box_a, False, "", None),
        7: ("trigger_portal_cleanser", "barrierhazard2_brush", box_a, False, "", None),
        5: ("prop_button", "entity-5", box_a, False, "model", None),
        1_000_000: ("pbench_plane", "wall", box_a, True, "", None),
    }
    identities = {4: "uid-4", 5: "uid-5", 7: "uid-7", 9: "uid-9"}

    merged = _merge_same_name_hazard_groups(entities, identities)

    assert set(merged) == {4}
    assert entities[4][2] == _union_axis_aligned_corners([(0, 0, 0), (10, 64, 194)])
    # Different-name hazards, plain entities, and synthetic geometry are
    # untouched; only the merged member's identity disappears.
    assert entities[7][2] == box_a
    assert set(identities) == {4, 5, 7}
    assert set(identities.values()) == {"uid-4", "uid-5", "uid-7"}
    assert set(entities) == {4, 5, 7, 1_000_000}


@pytest.mark.parametrize("classname", ["trigger_portal_cleanser", "trigger_hurt"])
@pytest.mark.parametrize("method", ["get_perception", "get_scene_perception"])
def test_same_name_hazard_brushes_merge_into_one_logical_box(observation, classname, method):
    controller, console = observation
    console.entities = [
        entity(index=9, classname=classname, policy="volatile",
               targetname="barrierhazard280703_brush",
               corners=[list(p) for p in product((100, 120), (-50, 10), (-10, 10))]),
        entity(index=4, classname=classname, policy="volatile",
               targetname="barrierhazard280703_brush",
               corners=[list(p) for p in product((100, 120), (10, 70), (-10, 10))]),
    ]

    result = getattr(controller, method)((640, 360))

    merged_corners = [list(p) for p in product((100, 120), (-50, 70), (-10, 10))]
    assert len(result["objects"]) == 1
    assert result["objects"][0]["entity_info"]["entity_index"] == 4
    assert result["objects"][0]["entity_info"]["targetname"] == "barrierhazard280703_brush"
    assert result["objects"][0]["bbox_3d"] == compact_world_bbox(merged_corners)
    assert len(result["_identity_registry"]) == 1
    assert controller.perception.metrics["merged_hazard_groups"] == 1
    # One trace covers the whole logical barrier.
    trace_indices = [args[1][0][0] for method, args in console.commands if method == "Trace"]
    assert trace_indices == [4]


def test_semantic_class_falls_back_from_targetname_to_classname():
    from pbench.control.perception.protocol import semantic_class_for
    assert semantic_class_for(
        "prop_dynamic", "cubedropper368468-cube_dropper_model",
    ) == "cube_dropper"
    assert semantic_class_for("func_brush", "angledClearPanel514286-paneltop_brush") == "glass_panel"
    assert semantic_class_for("prop_dynamic", "signage-03") == "dynamic_prop"
    assert semantic_class_for("prop_dynamic") == "dynamic_prop"
    assert semantic_class_for("func_clip_vphysics") == "gel_dropper"
    assert semantic_class_for("trigger_hurt") == "laser_field"
    assert semantic_class_for("prop_weighted_cube") == "weighted_cube"
    assert semantic_class_for("func_door") == "stair"
    assert semantic_class_for("func_clip_vphysics") == "gel_dropper"
    assert semantic_class_for("barrier") == "barrier"
    assert semantic_class_for(
        "prop_testchamber_door", "@entrance_airlock_door",
    ) == "pre_entrance_door"
    assert semantic_class_for(
        "prop_testchamber_door", "@entrance_door",
    ) == "entrance_door"


def test_semantic_class_subdivides_portals_by_color_and_link_state():
    from pbench.control.perception.protocol import (
        PORTAL_SEMANTIC_CLASSES, all_semantic_classes, semantic_class_for,
    )
    blue, orange = "models/portals/portal1.mdl", "models/portals/portal2.mdl"
    assert semantic_class_for(
        "prop_portal", None, blue, portal_pair_active=True,
    ) == "active_blue_portal"
    assert semantic_class_for(
        "prop_portal", None, blue, portal_pair_active=False,
    ) == "inactive_blue_portal"
    assert semantic_class_for(
        "prop_portal", None, orange, portal_pair_active=True,
    ) == "active_orange_portal"
    assert semantic_class_for(
        "prop_portal", None, orange, portal_pair_active=False,
    ) == "inactive_orange_portal"
    # Unknown link state, missing model, or an unrecognized portal model
    # all use the uncertain class.
    assert semantic_class_for("prop_portal", None, blue) == "uncertain_portal"
    assert semantic_class_for(
        "prop_portal", None, None, portal_pair_active=True,
    ) == "uncertain_portal"
    assert semantic_class_for(
        "prop_portal", None, "models/props/placeholder.mdl",
        portal_pair_active=True,
    ) == "uncertain_portal"
    assert PORTAL_SEMANTIC_CLASSES <= all_semantic_classes()
    assert "uncertain_portal" in all_semantic_classes()
    assert "portal" not in all_semantic_classes()
    assert semantic_class_for(
        "prop_testchamber_door", "@exit_door",
    ) == "exit_door"
    assert semantic_class_for(
        "prop_testchamber_door", "@mid_chamber_door",
    ) == "test_chamber_door"


def test_semantic_class_refines_cube_variants_by_model():
    from pbench.control.perception.protocol import semantic_class_for
    assert semantic_class_for(
        "prop_weighted_cube", model="models/props/metal_box.mdl",
    ) == "weighted_cube"
    assert semantic_class_for(
        "prop_weighted_cube", model="models/props/reflection_cube.mdl",
    ) == "reflection_cube"
    assert semantic_class_for(
        "prop_weighted_cube", model="models/props_gameplay/mp_ball.mdl",
    ) == "sphere_cube"
    # Unknown models keep the base class; lookups are case-insensitive.
    assert semantic_class_for(
        "prop_weighted_cube", model="models/props_gameplay/custom_cube.mdl",
    ) == "weighted_cube"
    assert semantic_class_for(
        "prop_weighted_cube", model="models/props/Reflection_Cube.mdl",
    ) == "reflection_cube"
    # The model never refines other classnames.
    assert semantic_class_for(
        "prop_floor_ball_button", model="models/props_gameplay/mp_ball.mdl",
    ) == "sphere_button"


def test_cube_model_refines_semantic_class_in_perception(observation):
    controller, console = observation
    console.entities = [
        entity(42, "prop_weighted_cube", policy="volatile",
               model="models/props/metal_box.mdl"),
        entity(43, "prop_weighted_cube", policy="volatile",
               model="models/props/reflection_cube.mdl"),
        entity(44, "prop_weighted_cube", policy="volatile",
               model="models/props_gameplay/mp_ball.mdl"),
    ]
    for cube in console.entities:
        cube["targetname"] = f"cubedropper{cube['entity_index']}-cube_dropper_box"
    result = controller.get_scene_perception((640, 360))
    by_target = {info["targetname"]: info
                 for info in (item["entity_info"] for item in result["objects"])}
    assert (by_target["cubedropper42-cube_dropper_box"]["semantic_class"]
            == "weighted_cube")
    assert (by_target["cubedropper43-cube_dropper_box"]["semantic_class"]
            == "reflection_cube")
    assert (by_target["cubedropper44-cube_dropper_box"]["semantic_class"]
            == "sphere_cube")
    assert (by_target["cubedropper43-cube_dropper_box"]["model"]
            == "models/props/reflection_cube.mdl")
    registry = {entry["targetname"]: entry for entry in result["_identity_registry"]}
    assert registry["cubedropper44-cube_dropper_box"]["semantic_class"] == "sphere_cube"


def test_targetname_refines_generic_classname_semantics(observation):
    controller, console = observation
    console.entities = [entity(42, "prop_dynamic")]
    console.entities[0]["targetname"] = "cubedropper368468-cube_dropper_model"
    console.entities.append(entity(43, "prop_dynamic"))
    console.entities.append(entity(44, "func_brush"))
    console.entities[2]["targetname"] = "angledClearPanel514286-paneltop_brush"
    result = controller.get_scene_perception((640, 360))
    by_target = {info["targetname"]: info
                 for info in (item["entity_info"] for item in result["objects"])}
    assert by_target["cubedropper368468-cube_dropper_model"]["semantic_class"] == "cube_dropper"
    assert by_target["entity-43"]["semantic_class"] == "dynamic_prop"
    assert by_target["angledClearPanel514286-paneltop_brush"]["semantic_class"] == "glass_panel"
    registry = {entry["targetname"]: entry for entry in result["_identity_registry"]}
    assert registry["cubedropper368468-cube_dropper_model"]["semantic_class"] == "cube_dropper"
    assert registry["angledClearPanel514286-paneltop_brush"]["semantic_class"] == "glass_panel"


def test_instance_identity_survives_queries_and_changes_for_reused_index(observation):
    controller, console = observation
    console.entities[0]["instance_uid"] = "life-1:instance-1"
    first = controller.get_scene_perception((640, 360))
    second = controller.get_scene_perception((640, 360))
    assert first["objects"][0]["_identity"] == second["objects"][0]["_identity"]
    console.entities[0]["instance_uid"] = "life-1:instance-2"
    console.entities[0]["revision"] += 1
    third = controller.get_scene_perception((640, 360))
    assert third["objects"][0]["_identity"] != first["objects"][0]["_identity"]


def test_live_geometry_and_head_pose_refresh_without_extra_queries(observation):
    controller, console = observation
    console.entities = [entity(classname="prop_weighted_cube", policy="volatile")]
    first = controller.get_scene_perception((640, 360))
    command_count = len(console.commands)
    console.entities[0]["corners"] = box(200)

    def move_camera(method, items):
        if method == "Begin":
            items[0]["eye"] = [10, 0, 0]
        return items

    console.mutate = move_camera
    second = controller.get_scene_perception((640, 360))
    assert second["head_pose"]["position"] == [10, 0, 0]
    assert second["objects"][0]["bbox_3d"]["center"] == [210, 0, 0]
    assert first["head_pose"]["position"] == [0, 0, 0]
    assert first["objects"][0]["bbox_3d"]["center"] == [110, 0, 0]
    assert len(console.commands) == 2 * command_count
    console.visible_mask = 0
    hidden = controller.get_scene_perception((640, 360))
    assert hidden["objects"] == []
    assert hidden["head_pose"] == second["head_pose"]


def test_scene_segmentation_keeps_private_identity_registry_for_offscreen_grounding(
    observation,
):
    controller, console = observation
    console.entities[0]["instance_uid"] = "life-1:instance-1"

    result = controller.get_scene_perception((640, 360))

    assert result["_identity_registry"] == [{
        "targetname": console.entities[0]["targetname"],
        "entity_index": 42,
        "prop_class": "prop_button",
        "model": "models/props/placeholder.mdl",
        "portal_pair_active": None,
        "semantic_class": "pedestal_button",
        "_identity": "life-1:instance-1",
    }]


def test_portal_pair_state_subdivides_the_semantic_class(observation):
    controller, console = observation

    def portal_entity(model):
        entry = entity(classname="prop_portal", policy="volatile")
        entry["model"] = model
        return entry

    for model, pair_active in (
        ("models/portals/portal1.mdl", True),
        ("models/portals/portal1.mdl", False),
        ("models/portals/portal2.mdl", True),
        ("models/portals/portal2.mdl", False),
    ):
        console.entities = [portal_entity(model)]
        console.entities[0]["portal_pair_active"] = pair_active
        result = controller.get_scene_perception((640, 360))
        info = result["objects"][0]["entity_info"]
        expected = (
            ("active" if pair_active else "inactive")
            + ("_blue_portal" if "portal1" in model else "_orange_portal")
        )
        assert info["semantic_class"] == expected, (model, pair_active)
        registry = result["_identity_registry"][0]
        assert registry["portal_pair_active"] is pair_active
        assert registry["semantic_class"] == expected

    # A missing link state (stale vscripts) and an unknown portal model both
    # use the uncertain_portal class.
    console.entities = [portal_entity("models/portals/portal1.mdl")]
    result = controller.get_scene_perception((640, 360))
    assert result["objects"][0]["entity_info"]["semantic_class"] == "uncertain_portal"
    console.entities = [portal_entity("models/props/placeholder.mdl")]
    console.entities[0]["portal_pair_active"] = True
    result = controller.get_scene_perception((640, 360))
    assert result["objects"][0]["entity_info"]["semantic_class"] == "uncertain_portal"


@pytest.mark.parametrize("new_asset", [plane(), entity(index=43)])
def test_gate_reveals_previously_uncached_old_geometry(observation, new_asset):
    controller, console = observation
    console.entities = [entity(classname="prop_testchamber_door", policy="moving", revision=5)]
    controller.get_scene_perception((640, 360))
    console.entities.append(new_asset)
    result = controller.get_scene_perception((640, 360))
    assert len(result["objects"]) == 2
    reads = [args for method, args in console.commands if method == "Read"]
    assert reads[-1][1:] == [1, 1, 0]
    warm = controller.get_scene_perception((640, 360))
    assert warm["objects"] == result["objects"]
    assert controller.perception.metrics["static_cache_hits"] == 1


@pytest.mark.parametrize("corruption", ["identity", "missing_corners"])
def test_cache_refill_rejects_inconsistent_geometry_without_publishing(observation, corruption):
    controller, console = observation
    console.entities = [entity(revision=5)]
    previous = controller.get_scene_perception((640, 360))
    cached = copy.deepcopy(controller.perception._scene_geometry_cache)
    console.entities.append(plane())

    def corrupt_refill(method, items):
        if method == "Read" and len(items) == 1 and items[0].get("synthetic"):
            if corruption == "identity":
                items[0]["targetname"] = "changed-plane"
            else:
                items[0].pop("corners", None)
        return items

    console.mutate = corrupt_refill
    with pytest.raises(RuntimeError, match="invalid segmentation geometry"):
        controller.get_scene_perception((640, 360))
    assert controller.perception._latest_segmentation == previous
    assert controller.perception._scene_geometry_cache == cached


def test_dynamic_geometry_and_replaced_entity_index_update(observation):
    controller, console = observation
    console.entities = [entity(classname="prop_weighted_cube", policy="volatile")]
    before = controller.get_scene_perception((640, 360))
    console.entities = [entity(classname="prop_weighted_cube", policy="volatile", revision=2, corners=box(200))]
    after = controller.get_scene_perception((640, 360))
    assert before["objects"][0]["segments"] != after["objects"][0]["segments"]
    console.entities = [entity(index=99, classname="prop_weighted_cube", policy="volatile", revision=3)]
    assert controller.get_scene_perception((640, 360))["objects"][0]["entity_info"]["entity_index"] == 99


@pytest.mark.parametrize("change", ["epoch", "generation", "revision"])
def test_static_cache_invalidates_on_map_or_handle_change(observation, change):
    controller, console = observation
    controller.get_scene_perception((640, 360))
    if change == "epoch":
        console.epoch = "new-map"
    elif change == "generation":
        console.generation += 1
    else:
        console.entities[0]["revision"] = 2
    console.entities[0]["corners"] = box(200)
    controller.get_scene_perception((640, 360))
    assert controller.perception.metrics["static_cache_hits"] == 0


def test_cache_is_separate_for_class_filters_and_prunes_deleted_assets(observation):
    controller, console = observation
    console.entities.append(entity(index=43, classname="prop_laser_relay", revision=2))
    controller.get_scene_perception((640, 360), classnames=["prop_button"])
    controller.get_scene_perception((640, 360), classnames=["prop_laser_relay"])
    assert [args[3] for method, args in console.commands if method == "Read"] == [0, 0]
    console.entities = []
    assert controller.get_scene_perception((640, 360), classnames=["prop_button"])["objects"] == []
    assert controller.perception._scene_geometry_cache[("prop_button",)]["assets"] == {}


@pytest.mark.parametrize("method", ["Begin", "Read", "Trace", "Finish"])
def test_failure_never_publishes_partial_observation_or_cache(observation, method):
    controller, console = observation
    previous = controller.get_scene_perception((640, 360))
    cache = copy.deepcopy(controller.perception._scene_geometry_cache)
    console.fail = method
    with pytest.raises(RuntimeError, match="registry changed"):
        controller.get_scene_perception((640, 360))
    assert controller.perception._latest_segmentation == previous
    assert controller.perception._scene_geometry_cache == cache


@pytest.mark.parametrize("method", ["Read", "Trace"])
def test_truncated_batches_fail(observation, method):
    controller, console = observation
    console.mutate = lambda current, items: [] if current == method else items
    with pytest.raises(RuntimeError, match="incomplete"):
        controller.get_scene_perception((640, 360))


def test_invalid_trace_identity_or_mask_fails(observation):
    controller, console = observation
    console.mutate = lambda method, items: [dict(entity_index=42, visible_mask=256)] if method == "Trace" else items
    with pytest.raises(RuntimeError, match="raytrace"):
        controller.get_scene_perception((640, 360))


def test_no_visible_objects_and_empty_geometry_do_not_trace(observation):
    controller, console = observation
    console.entities = [entity(corners=box(-200)), entity(index=43, corners=[])]
    assert controller.get_scene_perception((640, 360))["objects"] == []
    assert "Trace" not in [method for method, _ in console.commands]
    assert console.commands[-1][0] == "Finish"


def test_occlusion_controls_output_and_requests_have_bounded_surface_samples(observation):
    controller, console = observation
    console.visible_mask = 0
    assert controller.get_scene_perception((640, 360))["objects"] == []
    trace = next(args for method, args in console.commands if method == "Trace")
    assert trace[1][0][0] == 42
    assert len(trace[1][0][1]) == 8
    assert all(len(point) == 3 for point in trace[1][0][1])


def test_generic_uses_same_projection_without_scene_cache(observation):
    controller, console = observation
    console.entities[0]["policy"] = "volatile"
    first = controller.get_perception((640, 360))
    second = controller.get_perception((640, 360))
    assert first["objects"] == second["objects"]
    assert console.commands[0][1][0] is False
    assert not controller.perception._scene_geometry_cache


def test_scene_segmentation_returns_registered_plane_without_entity_identity(observation):
    controller, console = observation
    console.entities = [plane()]
    result = controller.get_scene_perception((640, 360), classnames=["pbench_plane"])
    assert len(result["objects"]) == 1
    info = result["objects"][0]["entity_info"]
    assert info == {
        "targetname": "portal_surface",
        "entity_index": None,
        "prop_class": "pbench_plane",
        "model": None,
        "semantic_class": "shootable_plane",
    }
    assert controller.resolve_bbox_label(1).targetname == "portal_surface"


def test_requested_volumes_annotate_as_synthetic_objects(observation):
    controller, console = observation
    console.volumes = [volume(1_000_001), volume(1_000_002)]
    console.volumes[1]["targetname"] = "volume_exit"
    result = controller.get_scene_perception((640, 360), include_volumes=True)
    assert [item["entity_info"]["semantic_class"] for item in result["objects"]] == [
        "pedestal_button", "checkpoint_volume", "checkpoint_volume"]
    volume_info = result["objects"][1]["entity_info"]
    assert volume_info == {
        "targetname": "volume_checkpoint",
        "entity_index": None,
        "prop_class": "pbench_volume",
        "model": None,
        "semantic_class": "checkpoint_volume",
    }
    assert result["objects"][1]["bbox_3d"] == compact_world_bbox(box())
    assert controller.resolve_bbox_label(3).targetname == "volume_exit"
    registry = {entry["targetname"]: entry for entry in result["_identity_registry"]}
    assert registry["volume_checkpoint"]["entity_index"] is None
    warm = controller.get_scene_perception((640, 360), include_volumes=True)
    assert warm["objects"] == result["objects"]
    assert controller.perception.metrics["static_cache_hits"] == 3


def test_volumes_stay_hidden_without_the_request_even_when_registered(observation):
    controller, console = observation
    console.volumes = [volume(1_000_001)]
    result = controller.get_scene_perception((640, 360))
    assert [item["entity_info"]["semantic_class"] for item in result["objects"]] == [
        "pedestal_button"]
    begins = [args for method, args in console.commands if method == "Begin"]
    assert all(args[3] is False for args in begins)


def test_volume_cache_refill_recovers_after_a_flag_flip(observation):
    controller, console = observation
    console.volumes = [volume(1_000_001)]
    controller.get_scene_perception((640, 360))
    first = controller.get_scene_perception((640, 360), include_volumes=True)
    assert len(first["objects"]) == 2
    second = controller.get_scene_perception((640, 360), include_volumes=True)
    assert second["objects"] == first["objects"]


def test_layout_3d_lists_every_snapshot_member_unfiltered_by_visibility(observation):
    controller, console = observation
    console.entities = [
        entity(index=42),
        entity(index=7, classname="prop_testchamber_door", policy="volatile",
               targetname="@exit_door"),
    ]
    console.volumes = [volume(1_000_001)]
    console.visible_mask = 0  # nothing visible: objects empty, layout full

    result = controller.get_scene_perception(
        (640, 360), include_volumes=True, include_layout=True)

    assert result["objects"] == []
    layout = result["layout_3d"]
    assert layout["head_pose"] == result["head_pose"]
    assert [(item["prop_class"], item["targetname"]) for item in layout["objects"]] == [
        ("pbench_volume", "volume_checkpoint"),
        ("prop_button", "entity-42"),
        ("prop_testchamber_door", "@exit_door"),
    ]
    assert all(item["bbox_3d"] == compact_world_bbox(box()) for item in layout["objects"])
    assert {item["semantic_class"] for item in layout["objects"]} == {
        "checkpoint_volume", "pedestal_button", "exit_door"}


def test_layout_3d_stays_absent_without_the_request(observation):
    controller, _console = observation
    result = controller.get_scene_perception((640, 360))
    assert "layout_3d" not in result
    assert "layout_3d" not in controller.perception.latest_snapshot


def test_layout_3d_is_rejected_outside_scene_perception(observation):
    controller, _console = observation
    with pytest.raises(ValueError, match="layout annotation requires scene perception"):
        controller.get_perception((640, 360), include_layout=True)


def test_layout_3d_drops_dormant_members_without_geometry(observation):
    controller, console = observation
    dormant = entity(index=42)
    dormant["corners"] = []
    console.entities = [dormant]

    result = controller.get_scene_perception((640, 360), include_layout=True)

    assert result["layout_3d"]["objects"] == []


def test_layout_bypasses_the_seen_gate_while_objects_stay_gated(observation):
    controller, console = observation
    console.entities = [
        entity(index=28, classname="prop_testchamber_door", targetname="@entrance_door"),
        entity(index=42),
    ]
    console.gate_open = False
    console.gate_door_index = 28

    result = controller.get_scene_perception((640, 360), include_layout=True)

    # The projected-object pipeline keeps its pre-entry collapse.
    assert [item["entity_info"]["targetname"] for item in result["objects"]] == [
        "@entrance_door"]
    assert [entry["targetname"] for entry in result["_identity_registry"]] == [
        "@entrance_door"]
    # The layout alone sees through the gate; only active_when gates it.
    assert [(item["prop_class"], item["targetname"])
            for item in result["layout_3d"]["objects"]] == [
        ("prop_button", "entity-42"),
        ("prop_testchamber_door", "@entrance_door"),
    ]
    begins = [args for method, args in console.commands if method == "Begin"]
    assert begins[0][4] is True


def test_seen_gate_still_collapses_the_snapshot_without_the_layout_request(observation):
    controller, console = observation
    console.entities = [
        entity(index=28, classname="prop_testchamber_door", targetname="@entrance_door"),
        entity(index=42),
    ]
    console.gate_open = False
    console.gate_door_index = 28

    result = controller.get_scene_perception((640, 360))

    assert [item["entity_info"]["targetname"] for item in result["objects"]] == [
        "@entrance_door"]
    assert [entry["targetname"] for entry in result["_identity_registry"]] == [
        "@entrance_door"]
    assert "layout_3d" not in result
    begins = [args for method, args in console.commands if method == "Begin"]
    assert len(begins[0]) == 4


def test_generic_rejects_synthetic_plane_payload(observation):
    controller, console = observation
    console.entities = [plane()]
    with pytest.raises(RuntimeError, match="invalid segmentation geometry"):
        controller.get_perception((640, 360), classnames=["pbench_plane"])


@pytest.mark.parametrize("kwargs", [
    {"batch_size": 0}, {"batch_size": True}, {"batch_size": 1.5},
    {"max_distance": float("nan")}, {"visibility_mode": "bad"},
    {"classnames": ["pbench_volume"]}, {"classnames": ["unknown"]},
    {"include_volumes": 1},
])
def test_invalid_arguments_do_not_query(observation, kwargs):
    controller, console = observation
    with pytest.raises(ValueError):
        controller.get_scene_perception((640, 360), **kwargs)
    assert not console.commands


def test_volume_annotation_is_rejected_outside_scene_perception(observation):
    controller, console = observation
    with pytest.raises(ValueError, match="requires scene perception"):
        controller.get_perception((640, 360), include_volumes=True)
    assert not console.commands


def test_camera_projection_clips_edges_and_rejects_behind_view():
    camera = Camera((0, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 1), 1, 1)
    assert camera.project_box(world_corners(box(-200))) == ()
    corners = tuple(product((0.005, 100), (-200, 200), (-10, 10)))
    segments = camera.project_box(corners)
    assert segments
    assert all(0 <= v <= 1 for segment in segments for point in segment for v in point)
    assert camera.corner_mask(world_corners(box()), 4096, "all_corners") == 255
    assert camera.corner_mask(world_corners(box()), 4096, "nearest_corner").bit_count() == 1
    assert camera.corner_mask(world_corners(box()), 50, "all_corners") == 0


def _class_rules(script):
    """The ClassRules table as {classname: rule body} from the VScript source."""
    table = script.split("::PBench.Segmentation.ClassRules <- {", 1)[1].split("};", 1)[0]
    return dict(re.findall(r"^    ([a-z_]+)\s*=\s*\{([^}]*)\}", table, re.MULTILINE))


def test_wire_class_ids_match_vscript_and_new_classes_are_supported():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/segmentation.nut").read_text(encoding="utf-8")
    classes = script.split("::PBench.Segmentation.Classes <- [", 1)[1].split("];", 1)[0]
    assert tuple(re.findall(r'"([a-z_]+)"', classes)) == SUPPORTED_INSTANCE_CLASSNAMES
    volatile = {name for name, body in _class_rules(script).items()
                if "volatile = true" in body}
    assert volatile == set(VOLATILE_CLASSES)


def test_vscript_filters_barrier_volumes_and_non_stair_doors_before_adding():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/segmentation.nut").read_text(encoding="utf-8")
    rules = _class_rules(script)
    # Prefix filters live in the rules table: hazard triggers are the
    # puzzle-maker's barrier hazards only, stairs are func_door brushes
    # named stairs*.
    assert 'prefix = "barrierhazard"' in rules["trigger_hurt"]
    assert 'prefix = "barrierhazard"' in rules["trigger_portal_cleanser"]
    assert 'prefix = "stairs"' in rules["func_door"]
    body = script.split("::PBench.Segmentation.Add <- function", 1)[1].split(
        "::PBench.Segmentation.AddPlane <- function", 1
    )[0]
    assert '::PBench.Segmentation.RulesFor(classname)' in body
    assert '::PBench.Entity.GetName(ent)' in body
    assert "targetname.find(rules.prefix) != 0) return;" in body
    # Spec active_when gates hide deactivated objects before they can enter
    # the snapshot.
    assert '::PBench.Segmentation.GateOpen(targetname)' in body
    # Shape-matched glass/grate clips are rewritten to the barrier wire
    # class before entering the snapshot, so Python maps them by classname.
    assert '"shape_rename" in rules' in body
    assert '::PBench.Entity.MatchClipShape(ent)' in body
    assert body.index("targetname.find(rules.prefix)") < body.index("snap.items.append(item)")
    assert body.index("GateOpen(targetname)") < body.index("snap.items.append(item)")
    # Every shape profile needs a sweep rule: scene mode merges those
    # classes into cached rectangles instead of the per-pane sweep.
    entity_script = (Path(__file__).parents[2] / "vscripts/pbench/lib/source_entity.nut").read_text(encoding="utf-8")
    profiles = entity_script.split("ClipShapeProfiles <- [", 1)[1].split("];", 1)[0]
    shape_names = set(re.findall(r'name = "([a-z_]+)"', profiles))
    assert shape_names and all("sweep =" in rules[name] for name in shape_names)
    assert 'enumerate = "portals"' in rules["prop_portal"]


def test_scene_snapshot_filters_candidates_with_shared_seen_gate():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/segmentation.nut").read_text(encoding="utf-8")
    body = script.split("::PBench.Segmentation.Begin <- function", 1)[1].split(
        "::PBench.Segmentation.Read <- function", 1
    )[0]
    # The layout request rides an optional fifth Begin argument.
    assert "includeLayout = false" in body.split("\n", 1)[0]
    gate = body.index("if (scene && !::PBench.Seen.IsGateOpen())")
    publish = body.index("::PBench.Segmentation.Snapshot = snap;")
    filtered = body[gate:publish]
    assert "::PBench.MapEntity.Resolve(::PBench.Seen.Gate.door)" in filtered
    assert "!item.synthetic && (item.ent == entrance" in filtered
    assert 'item.targetname == "@entrance_airlock_door"' in filtered
    # Without layout keep the entrance and every physical airlock instance.
    assert "snap.items = retained;" in filtered
    assert "snap.by_index.clear();" in filtered
    assert "else if (entryDoor) retained.append(item);" in filtered
    assert "snap.by_index.rawset(item.index, item);" in filtered
    # With it, hidden members are only marked: the layout stays whole-scene
    # while objects, traces, and the registry keep treating them as absent.
    assert "if (includeLayout)" in filtered
    assert "item.gate_hidden <- true" in filtered
    assert filtered.index("if (includeLayout)") < filtered.index("snap.items = retained;")
    assert body.index("Entities.FindByClassname") < gate < publish
    # The hidden marker reaches Python through the Read wire payload.
    read = script.split("::PBench.Segmentation.Read <- function", 1)[1]
    assert 'item.rawin("gate_hidden")' in read


def test_segmentation_visibility_uses_transparent_trace_with_legacy_fallback():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/api.nut").read_text(encoding="utf-8")
    body = script.split(
        "::PBench.ApiControl.IsCachedFrustumPointUnoccluded <- function", 1
    )[1].split("::PBench.ApiControl.ProjectedPointJson <- function", 1)[0]
    assert body.count("TransparentTraceClear(") == 1
    assert body.index("TransparentTraceClear(") < body.index("TraceLine(")
    assert '"TransparentTraceClear" in ::PBench.Entity' in body


def test_vscript_expands_registered_planes_along_their_normal():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/segmentation.nut").read_text(encoding="utf-8")
    body = script.split("::PBench.Segmentation.AddPlane <- function", 1)[1].split(
        "::PBench.Segmentation.Begin <- function", 1
    )[0]
    assert "plane.normal * (plane.thickness * 0.5)" in body
    assert "plane.corner + plane.u + plane.v" in body
    assert 'classname = "pbench_plane"' in body
    assert "synthetic = true" in body


def test_vscript_center_query_resolves_synthetic_geometry_before_engine_entities():
    script = (Path(__file__).parents[2] / "vscripts/pbench/control/api.nut").read_text(encoding="utf-8")
    helper = script.split("::PBench.ApiControl.GeometryCenter <- function", 1)[1].split(
        "::PBench.ApiControl.GetEntityCenterJson <- function", 1
    )[0]
    assert '::PBench.Plane.Items[targetName].origin' in helper
    assert 'volume.corner + (volume.a + volume.b + volume.c) * 0.5' in helper
    assert '"Plane" in ::PBench' in helper
    assert '"Volume" in ::PBench' in helper
    body = script.split("::PBench.ApiControl.GetEntityCenterJson <- function", 1)[1].split(
        "::PBench.ApiControl.GetEntityClassnameJson <- function", 1
    )[0]
    geometry_first = body.index("::PBench.ApiControl.GeometryCenter(targetName)")
    assert geometry_first < body.index("::PBench.ApiControl.ResolveEntity(targetName, entityIndex)")
    # Synthetic geometry carries no engine index; the placeholder must stay
    # numeric so Python's int() parse keeps working.
    assert 'entity_index\\":-1' in body


def test_trace_batches_stay_below_console_input_limit(observation):
    controller, console = observation
    console.entities = [entity(index=i, policy="volatile", revision=i) for i in range(1, 65)]
    result = controller.get_scene_perception((640, 360), batch_size=64)
    assert len(result["objects"]) == 64
    trace_args = [args for method, args in console.commands if method == "Trace"]
    assert all(len(args[1]) <= 16 for args in trace_args)
    assert all(len(json.dumps(args[1], separators=(",", ":"))) <= 400 for args in trace_args)


def test_expected_projection_coordinates():
    camera = Camera((0, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 1), 1, 1)
    segments = camera.project_box(world_corners(box()))
    assert segments[0] == ((0.55, 0.55), (0.55, 0.45))
    assert len(segments) == 12


@pytest.mark.parametrize("height", [10, 300])
def test_surface_samples_detect_boxes_with_all_corners_outside(observation, height):
    controller, console = observation
    corners = tuple(product((100, 120), (-300, 300), (-height, height)))
    camera = Camera((0, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 1), 1, 1)
    assert camera.corner_mask(corners, 4096, "all_corners") == 0
    samples = camera.visibility_samples(corners, 4096)
    assert len(samples) == 8
    assert samples == camera.visibility_samples(corners, 4096)
    assert samples[0] == pytest.approx((100, 0, 0))
    for x, y, z in samples:
        assert x == pytest.approx(100)
        assert abs(y) <= x and abs(z) <= x
    console.entities = [entity(corners=corners)]
    result = controller.get_scene_perception((640, 360))
    assert len(result["objects"]) == 1
    if height == 300:
        assert result["objects"][0]["segments"] == []
    console.visible_mask = 0
    assert controller.get_scene_perception((640, 360))["objects"] == []


def test_surface_sampling_handles_rotation_near_plane_and_distance():
    import math

    camera = Camera((0, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 1), 1, 1)
    assert camera.visibility_samples(world_corners(box(-200)), 4096) == ()
    assert camera.visibility_samples(world_corners(box()), 50) == ()
    assert len(camera.visibility_samples(world_corners(box()), 4096, "nearest_corner")) == 1
    for depth in (5, 100):
        c = math.sqrt(0.5)
        corners = tuple((depth + c * x - c * y, c * x + c * y, z)
                        for x, y, z in product((-10, 10), (-30, 30), (-10, 10)))
        samples = camera.visibility_samples(corners, 4096)
        assert 1 <= len(samples) <= 8
        for x, y, z in samples:
            assert x >= 0.01 - 1e-8 and abs(y) <= x + 1e-8 and abs(z) <= x + 1e-8
            local_x, local_y = c * (x - depth + y), c * (y - x + depth)
            assert abs(local_x) <= 10 + 1e-7 and abs(local_y) <= 30 + 1e-7
            assert min(abs(abs(local_x) - 10), abs(abs(local_y) - 30), abs(abs(z) - 10)) < 1e-7


def test_projected_bounds_include_face_interiors_outside_wireframe():
    camera = Camera((0, 0, 0), (1, 0, 0), (0, -1, 0), (0, 0, 1), 1, 1)
    covering = tuple(product((100, 120), (-300, 300), (-300, 300)))
    assert camera.project_box(covering) == ()
    assert camera.project_bounds(covering) == pytest.approx((0, 0, 1, 1))
    partial = tuple(product((100, 120), (-300, 300), (-300, 20)))
    assert camera.project_bounds(partial) == pytest.approx((0, 0.4, 1, 1))
    assert camera.project_bounds(world_corners(box(-200))) is None
    assert camera.project_bounds(world_corners(box())) == pytest.approx((0.45, 0.45, 0.55, 0.55))


def test_2d_drawing_uses_face_bounds_without_changing_3d(controller):
    from pbench.control import InstanceProjectionResult, ProjectedInstance

    instance = ProjectedInstance(1, targetname="", segments=(((0, 0.7), (1, 0.3)),),
                                 bbox_2d=(0, 0.3, 1, 1))
    result = InstanceProjectionResult(instances=(instance,), instance_id_to_targetname={1: ""})
    image_2d = controller.draw_instance_bboxes(result, (100, 100), draw_bbox_type="2d")
    image_3d = controller.draw_instance_bboxes(result, (100, 100), draw_bbox_type="3d")
    image_default = controller.draw_instance_bboxes(result, (100, 100))
    assert (image_default == image_3d).all()
    assert image_2d[99, 50].any()
    assert not image_3d[99, 50].any()
    snapshot = controller.perception._segmentation_snapshot((100, 100), (instance,))
    assert snapshot["objects"][0]["bbox_2d"] == [0, 0.3, 1, 1]


def test_bbox_label_layout_stays_attached_and_avoids_existing_labels():
    from pbench.control.perception.rendering import (
        _intersection_area,
        _select_bbox_label_rect,
    )

    bounds = [(20, 30, 80, 90), (55, 35, 115, 95), (0, 0, 35, 30)]
    labels = [(0, 0, 60, 25)]  # Reserved frame metadata header.
    for bbox in bounds:
        label = _select_bbox_label_rect(bbox, (24, 20), (140, 120), bounds, labels)
        assert 0 <= label[0] < label[2] <= 140
        assert 0 <= label[1] < label[3] <= 120
        assert not any(_intersection_area(label, previous) for previous in labels)
        left, top, right, bottom = bbox
        expected_anchors = {
            (left, top - 20), (left - 24, top), (left, top),
            (right - 24, top - 20), (right, top), (right - 24, top),
            (left, bottom), (left - 24, bottom - 20), (left, bottom - 20),
            (right - 24, bottom), (right, bottom - 20), (right - 24, bottom - 20),
        }
        assert label[:2] in expected_anchors
        labels.append(label)


def test_rendered_bbox_labels_are_black_on_bbox_color_and_frame_labels_show_time():
    import numpy as np
    from pbench.control import InstanceProjectionResult, ProjectedInstance
    from pbench.control.perception.rendering import draw_frame_label, draw_instance_bboxes

    background = np.full((120, 160, 3), 127, dtype=np.uint8)
    instance = ProjectedInstance(
        1, targetname="", segments=(), bbox_2d=(0.25, 0.3, 0.65, 0.75),
    )
    result = InstanceProjectionResult(
        instances=(instance,), instance_id_to_targetname={1: ""},
    )
    semantic = draw_instance_bboxes(
        result, (160, 120), background_bgr=background, draw_bbox_type="2d",
    )
    assert np.any(np.all(semantic == 0, axis=2))
    label_color_bgr = (0, 255, 255)
    assert np.any(np.all(semantic == label_color_bgr, axis=2))

    plain = draw_frame_label(background, life_id=2, env_step=7)
    timed = draw_frame_label(
        background, life_id=2, env_step=7, game_time_seconds=12.34,
    )
    assert not np.array_equal(plain, timed)
    same_second = draw_frame_label(
        background, life_id=2, env_step=7, game_time_seconds=12.32,
    )
    assert np.array_equal(timed, same_second)

    from pbench.control.perception.rendering import frame_label_bounds

    # The label is a fixed top-left band: 40% of the width, 15% of the
    # height, at every model image size and regardless of the text.
    for width, height in ((426, 240), (320, 180), (852, 480)):
        bounds = frame_label_bounds(
            (width, height), life_id=12, env_step=345, game_time_seconds=298.7)
        assert bounds == (0, 0, round(0.40 * width), round(0.12 * height))

    # Glyphs fill the band, so the text stays clearly readable: on a 426x240
    # canvas the painted text block reaches at least a third of the band.
    frame = draw_frame_label(
        np.zeros((240, 426, 3), dtype=np.uint8), life_id=1, env_step=3,
        game_time_seconds=7.8,
    )
    band = frame[: round(0.12 * 240)]
    bright = np.where((band > 100).all(axis=2))
    glyph_height = bright[0].max() - bright[0].min() + 1
    assert glyph_height >= round(0.12 * 240) / 3


def test_public_perception_renderer_switches_between_2d_and_3d_boxes():
    import numpy as np
    from pbench.control.perception.rendering import draw_perception_bboxes

    background = np.zeros((100, 100, 3), dtype=np.uint8)
    perception = {"exteroception": {"objects": [{
        "bbox_label": 1,
        "bbox_2d": [0.1, 0.1, 0.9, 0.9],
        "bbox_3d_segments": [[[0.3, 0.4], [0.7, 0.4]]],
    }]}}
    image_2d = draw_perception_bboxes(
        perception, background, draw_bbox_type="2d",
    )
    image_3d = draw_perception_bboxes(
        perception, background, draw_bbox_type="3d",
    )

    assert image_2d[10, 50].any()
    assert not image_3d[10, 50].any()
    assert image_3d[40, 50].any()


@pytest.mark.parametrize("classname,alias,expected", [
    ("prop_dynamic", "cube_dropper", "static"),
    ("prop_dynamic", "first_cube_dropper", "static"),
    ("prop_dynamic", "glass_panel1", "moving"),
    ("func_brush", "glass_panel", "moving"),
    ("prop_button", "button_on_platform", "static"),
    ("prop_portal", "uncertain_portal", "volatile"),
    ("trigger_hurt", "laser_field", "volatile"),
    ("trigger_portal_cleanser", "fizzler", "volatile"),
    ("func_door", "stair", "volatile"),
])
def test_map_policy_defaults_and_yaml_override(classname, alias, expected):
    assert geometry_policy(classname, alias) == expected
    raw = {"entities": {alias: {"classname": classname}}}
    spec = normalize_map_spec(raw, map_id="test")
    assert spec["entities"][0]["geometry_policy"] == expected
    raw["entities"][alias]["geometry_policy"] = "moving"
    assert normalize_map_spec(raw, map_id="test")["entities"][0]["geometry_policy"] == "moving"


def test_scene_perception_accepts_synthetic_barrier_rectangles(observation):
    controller, console = observation
    console.entities = [dict(
        entity_index=1_000_000, classname="barrier", targetname="barrier1",
        synthetic=True, policy="static", revision=1, corners=box(),
    )]
    perception = controller.get_scene_perception((640, 360))
    info = perception["objects"][0]["entity_info"]
    assert info["semantic_class"] == "barrier"
    assert info["prop_class"] == "barrier"
    assert info["entity_index"] is None


def test_vscript_merges_barrier_panes_into_cached_filled_rectangles():
    root = Path(__file__).parents[2]
    barrier = (root / "vscripts/pbench/map/barrier.nut").read_text(encoding="utf-8")
    script = (root / "vscripts/pbench/control/segmentation.nut").read_text(encoding="utf-8")
    # The merge pipeline lives in the map-level barrier module; segmentation
    # includes it and owns only the snapshot emission.
    assert 'IncludeScript("pbench/map/barrier")' in script
    assert "::PBench.Barrier.EnsureRects <- function" in barrier
    assert "::PBench.Segmentation.AddBarrierRect <- function" in script
    # The merged-rectangle cache is per map because panes never move.
    assert "::PBench.Barrier.BarrierMapName == mapName" in barrier
    body = script.split("::PBench.Segmentation.Begin <- function", 1)[1].split(
        "::PBench.Segmentation.Read <- function", 1
    )[0]
    assert "::PBench.Barrier.EnsureRects()" in body
    assert "::PBench.Segmentation.AddBarrierRect(snap, rect)" in body
    # The greedy cover grows downward only across fully occupied strips, so
    # every emitted rectangle is filled; an L covers as two rects, a U as three.
    layout = barrier.split("::PBench.Barrier._BarrierLayout <- function", 1)[1].split(
        "::PBench.Barrier.EnsureRects <- function", 1
    )[0]
    assert "canGrow" in layout
    assert "rawdelete" in layout
    # Geometry comes from actual union boundaries, never an assumed cell pitch.
    cover = barrier.split("::PBench.Barrier.EnsureRects <- function", 1)[1]
    assert "(rect.pMax - rect.pMin) * 0.5" in cover
    assert "(rect.qMax - rect.qMin) * 0.5" in cover
    assert "_BarrierEdges(pValues)" in layout
    assert "_BarrierEdges(qValues)" in layout


def test_barrier_shape_match_keeps_a_tight_per_axis_budget():
    script = (Path(__file__).parents[2] / "vscripts/pbench/lib/source_entity.nut").read_text(encoding="utf-8")
    # The thin axis is the discriminator between real 6-unit panes and
    # cell-wide but thicker lookalike clips (e.g. around flip panels); a
    # loose budget here re-introduces false-positive barriers.
    assert "::PBench.Entity.ClipShapeTolerance <- 2.0;" in script
    assert "{ name = \"barrier\", extents = [6.0, 130.0, 130.0] }" in script
