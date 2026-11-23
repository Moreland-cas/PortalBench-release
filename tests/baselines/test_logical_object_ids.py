"""Entity IDs distinguish engine indexes and reject ambiguous bindings."""
from unittest.mock import patch

import pytest

from pbench.env.benchmark.boundary import AgentObservationBoundary, _ObjectTable, make_object_id
from pbench.env.benchmark.observation import ObservationConfig
from tests.baselines.test_agent_protocol import boxes, observation, _plan_map_spec, _plan_layout


def test_id_cache_uses_entity_identity_and_keeps_both_indexes_consistent():
    table = _ObjectTable()
    table.bind("map")
    with patch("pbench.env.benchmark.boundary.make_object_id", wraps=make_object_id) as generate:
        first = table.obj_global_id(("cube", 1, "prop_weighted_cube"))
        assert table.obj_global_id(("cube", 1, "prop_weighted_cube")) == first
        assert generate.call_count == 1
        assert len(table.id_by_identity) == len(table.identity_by_id) == 1
        assert table.obj_global_id(("cube", 99, "prop_weighted_cube")) != first
        assert generate.call_count == 2
        assert len(table.id_by_identity) == len(table.identity_by_id) == 2
    with pytest.raises(RuntimeError, match="cannot change maps"):
        table.bind("different-map")


def test_short_hash_collision_is_rejected_without_poisoning_cache():
    table = _ObjectTable()
    table.bind("map")
    with patch("pbench.env.benchmark.boundary.make_object_id", return_value="deadbeef"):
        assert table.obj_global_id(("cube", 1, "prop_weighted_cube")) == "deadbeef"
        with pytest.raises(RuntimeError, match="hash collision"):
            table.obj_global_id(("button", 2, "prop_button"))
        assert len(table.id_by_identity) == len(table.identity_by_id) == 1
        assert table.obj_global_id(("cube", 1, "prop_weighted_cube")) == "deadbeef"


def test_real_map_airlock_doors_with_shared_targetname_keep_distinct_ids():
    table = _ObjectTable()
    table.bind("15313101830990199152/1783927390")
    left = table.obj_global_id(("@entrance_airlock_door", 39, "prop_testchamber_door"))
    right = table.obj_global_id(("@entrance_airlock_door", 100, "prop_testchamber_door"))
    assert left != right
    raw = boxes()
    raw["layout_3d"] = _plan_layout(
        ("@entrance_airlock_door", 39, "prop_testchamber_door", "pre_entrance_door"),
        ("@entrance_airlock_door", 100, "prop_testchamber_door", "pre_entrance_door"))
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, stable_object_ids=True, layout_3d=True),
        map_id="15313101830990199152/1783927390")
    prepared = boundary.prepare(observation(segmentation=raw))
    assert set(prepared.layout_3d["objects"]) == {left, right}


def test_duplicate_visible_identity_fails_instead_of_overwriting_target():
    raw = boxes("first", "second")
    raw["objects"][1]["entity_info"]["targetname"] = "plane_near_exit"
    raw["objects"][1]["entity_info"]["entity_index"] = 1
    boundary = AgentObservationBoundary(
        ObservationConfig(perception=True, stable_object_ids=True), map_id="map")
    with pytest.raises(RuntimeError, match="duplicate object identity.*multiple visible"):
        boundary.prepare(observation(segmentation=raw))


def test_duplicate_layout_logical_ids_fail_instead_of_overwriting_geometry():
    boundary = AgentObservationBoundary(
        ObservationConfig(perception=True, stable_object_ids=True, layout_3d=True), map_id="map")
    raw = boxes()
    raw["layout_3d"] = _plan_layout(("cube", 1, "prop_weighted_cube", "weighted_cube"),
                                   ("cube", 1, "prop_weighted_cube", "weighted_cube"))
    with pytest.raises(RuntimeError, match="duplicate object identity.*multiple layout"):
        boundary.prepare(observation(segmentation=raw))


def test_changed_index_updates_visible_and_layout_ids_without_rebinding_fixed_plan():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, stable_object_ids=True, layout_3d=True, solution_plan=True),
        map_id="map", map_spec=_plan_map_spec("use {cube}"))
    first_id = make_object_id("map", "cube-private", 1, "prop_weighted_cube")
    for step, index in enumerate((1, 99)):
        raw = boxes(f"uid-{index}")
        raw["objects"][0]["entity_info"].update(targetname="cube-private", entity_index=index)
        raw["layout_3d"] = _plan_layout(("cube-private", index, "prop_weighted_cube", "weighted_cube"))
        prepared = boundary.prepare(observation(env_step=step, life_id=step, segmentation=raw))
        current_id = make_object_id("map", "cube-private", index, "prop_weighted_cube")
        assert (current_id == first_id) == (index == 1)
        assert prepared.perception["exteroception"]["objects"][0]["obj_global_id"] == current_id
        assert set(prepared.layout_3d["objects"]) == {current_id}
        assert f"{{cube}}({first_id})" in prepared.solution_plan
        assert boundary.current_object_ids == {current_id: 1}
