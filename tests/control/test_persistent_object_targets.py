"""Frame selectors and global identities remain distinct and snapshot-bound."""
from dataclasses import replace

import numpy as np
import pytest

from pbench.env.benchmark.boundary import AgentObservationBoundary, make_object_id
from pbench.control import Action, ControlResult, EntityRef, ProjectedInstance
from pbench.control.actions import resolve_round
from pbench.env.benchmark.observation import AgentObservation, ObservationConfig


def snapshot(controller, *indices):
    raw = controller.perception._segmentation_snapshot((12, 8), tuple(
        ProjectedInstance(instance_id=index, entity_index=index,
                          targetname="duplicate-name", classname="prop_weighted_cube",
                          segments=(), bbox_2d=(0.1, 0.2, 0.4, 0.5))
        for index in indices))
    raw.update(horizontal_fov_degrees=90, vertical_fov_degrees=60)
    return raw


def test_public_objects_have_one_identity_and_only_delivered_targets_bind(controller):
    raw = snapshot(controller, 42, 43)
    # Private engine objects excluded from the delivered observation cannot
    # become targets just because the controller knows them.
    raw["objects"][1]["entity_info"]["semantic_class"] = "checkpoint_volume"
    raw["objects"][1]["entity_info"]["targetname"] = "hidden-volume"
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, stable_object_ids=True, obs_image_size=None), map_id="map")
    obs = AgentObservation(image=np.zeros((8, 12, 3), dtype=np.uint8),
                           agent_step=0, env_step=0, elapsed_seconds=0,
                           remaining_seconds=300, segmentation=raw)
    prepared = boundary.prepare(obs)
    objects = prepared.perception["exteroception"]["objects"]
    assert len(objects) == 1 and "bbox_label" not in objects[0]
    pid = objects[0]["obj_global_id"]
    controller.bind_visible_object_ids(raw["snapshot_id"], boundary.current_object_ids)
    assert controller.resolve_object_id(pid) == EntityRef(entity_index=42)
    hidden = make_object_id("map", "hidden-volume", 43, "prop_weighted_cube")
    with pytest.raises(ValueError, match="not visible"):
        controller.resolve_object_id(hidden)
    # A following observation without IDs must also clear the public mapping.
    boundary.config = replace(boundary.config, stable_object_ids=False)
    boundary.prepare(obs)
    assert boundary.current_object_ids == {}
    assert boundary.prepare(obs).perception["exteroception"]["objects"][0]["obj_frame_id"] == 1


@pytest.mark.parametrize("action_name", [
    "aim_at_entity", "approach_and_pick_up", "approach_and_press_button",
    "step_on_floor_button", "step_on_faith_plate", "place_cube_on_button",
    "climb_stairs", "traverse_door", "enter_funnel",
])
def test_every_selected_object_action_uses_current_visible_id(controller, action_name):
    raw = snapshot(controller, 42)
    controller.bind_visible_object_ids(raw["snapshot_id"], {"object_visible": 1})
    action = Action(action_name, {"obj_frame_id": 1})
    action.validate(allow_grounded=True)
    assert resolve_round([action], controller)[0].entity == EntityRef(entity_index=42)
    with pytest.raises(ValueError, match="unsupported arguments"):
        Action(action_name, {"bbox_label": 1}).validate(allow_grounded=True)
    bad = Action(action_name, {"obj_frame_id": 999})
    plans = resolve_round([bad, Action("wait", {"seconds": 0.1})], controller)
    assert all(isinstance(plan, ControlResult) and plan.rejected for plan in plans)
    assert "not present" in plans[0].reason
    assert "skipped" in plans[1].reason


def test_new_snapshot_invalidates_old_binding_and_never_retargets_reused_label(controller):
    first = snapshot(controller, 42)
    controller.bind_visible_object_ids(first["snapshot_id"], {"object_old": 1})
    assert controller.resolve_object_id("object_old").entity_index == 42
    second = snapshot(controller, 99)  # rendering index 1 now means a different object
    with pytest.raises(ValueError, match="current-frame"):
        controller.resolve_object_id("object_old")
    with pytest.raises(ValueError, match="current segmentation"):
        controller.bind_visible_object_ids(first["snapshot_id"], {"object_old": 1})
    controller.bind_visible_object_ids(second["snapshot_id"], {"object_new": 1})
    with pytest.raises(ValueError, match="not visible"):
        controller.resolve_object_id("object_old")
    assert controller.resolve_object_id("object_new").entity_index == 99


def test_visible_binding_is_detached_and_rejects_ambiguous_or_nonvisible_labels(controller):
    raw = snapshot(controller, 42)
    ids = {"object_visible": 1}
    controller.bind_visible_object_ids(raw["snapshot_id"], ids)
    ids["object_hidden"] = 1
    with pytest.raises(ValueError, match="not visible"):
        controller.resolve_object_id("object_hidden")
    for bad in ({"missing": 9}, {"one": 1, "two": 1}, {"one": True}):
        with pytest.raises(ValueError, match="distinct current-frame"):
            controller.bind_visible_object_ids(raw["snapshot_id"], bad)


def test_changed_index_gets_new_id_bound_to_each_current_snapshot(controller):
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, stable_object_ids=True, obs_image_size=None), map_id="map")
    expected_id = make_object_id("map", "duplicate-name", 42, "prop_weighted_cube")
    for step, index in enumerate((42, 99)):
        raw = snapshot(controller, index)
        if step:
            with pytest.raises(ValueError, match="current-frame"):
                controller.resolve_object_id(expected_id)
        previous_id = expected_id
        expected_id = make_object_id("map", "duplicate-name", index, "prop_weighted_cube")
        obs = AgentObservation(image=np.zeros((8, 12, 3), dtype=np.uint8), agent_step=step,
                               env_step=step, elapsed_seconds=0, remaining_seconds=300,
                               segmentation=raw)
        prepared = boundary.prepare(obs)
        assert prepared.perception["exteroception"]["objects"][0]["obj_global_id"] == expected_id
        controller.bind_visible_object_ids(raw["snapshot_id"], boundary.current_object_ids)
        if step:
            assert expected_id != previous_id
            with pytest.raises(ValueError, match="not visible"):
                controller.resolve_object_id(previous_id)
        action = Action("aim_at_entity", {"obj_frame_id": 1})
        assert resolve_round([action], controller)[0].entity == EntityRef(entity_index=index)


def test_runner_binds_public_targets_to_the_raw_snapshot_before_delivering_observation(
    controller, tmp_path,
):
    from pbench.experiments.runner import ExpRunner
    from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config

    runtime, clock = Runtime(), Clock()
    raw = snapshot(controller, 42)
    runtime.controller.get_scene_perception = lambda *args, **kwargs: raw
    runtime.controller.bind_visible_object_ids = controller.bind_visible_object_ids
    config = make_config(tmp_path)
    config = replace(config, environment=replace(config.environment, observation=ObservationConfig(
        perception=True, stable_object_ids=True, obs_image_size=None)))
    run = ExpRunner(runtime, config, agent=lambda obs: Action("wait", {"seconds": 0.1}),
                        monotonic=clock, agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
    try:
        obs = run.start()
        pid = obs.perception["exteroception"]["objects"][0]["obj_global_id"]
        assert controller.resolve_object_id(pid).entity_index == 42
        assert "snapshot_id" not in obs.segmentation
        assert "bbox_label" not in obs.perception["exteroception"]["objects"][0]
    finally:
        run.stop()


@pytest.mark.parametrize("value", [True, 0, -1, 1.5, "1"])
def test_object_action_requires_positive_integer_frame_id(value):
    with pytest.raises(ValueError):
        Action("aim_at_entity", {"obj_frame_id": value}).validate(allow_grounded=True)


def test_public_frame_binding_excludes_hidden_labels_and_expires(controller):
    raw = snapshot(controller, 42, 43)
    controller.bind_visible_frame_ids(raw["snapshot_id"], [1])
    action = Action("aim_at_entity", {"obj_frame_id": 1})
    frozen = resolve_round([action], controller)[0]
    assert frozen.entity == EntityRef(entity_index=42)
    hidden = resolve_round([Action("aim_at_entity", {"obj_frame_id": 2})], controller)[0]
    assert hidden.rejected and "not visible" in hidden.reason
    snapshot(controller, 99)
    stale = resolve_round([action], controller)[0]
    assert stale.rejected and "current-frame" in stale.reason
    assert frozen.entity == EntityRef(entity_index=42)


def test_object_action_rejects_global_identity_argument():
    with pytest.raises(ValueError, match="unsupported arguments"):
        Action("aim_at_entity", {"obj_global_id": "deadbeef"}).validate(allow_grounded=True)
