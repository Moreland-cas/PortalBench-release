"""Regression coverage for the benchmark's public information boundary."""
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.harnesses.pbench_baseline_harness.memory import AgentMemory, MemoryBudget, apply_memory_update
from pbench.env.benchmark.boundary import AgentObservationBoundary, execution_outcome, make_object_id
from pbench.harnesses.pbench_baseline_harness.context import agent_message_payload, observation_payload
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from pbench.harnesses.pbench_baseline_harness.agent import BaselineHarness
from pbench.env.benchmark.observation import ObservationConfig, public_events
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.experiments.runner import ExpRunner, run_experiment
from pbench.tools.supervise_baseline.server import SupervisedRunState
from pbench.control import ControlResult
from tests.support.experiment import Runtime, Clock, AgentEnvironment, Controller, make_config


def test_direct_output_uses_attempt_directory_and_refuses_overwrite(tmp_path):
    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, output_layout="direct"))
    clock = Clock()

    def make_run():
        return ExpRunner(Runtime(), config, agent=lambda obs: None, monotonic=clock,
            agent_env_factory=lambda runtime, config, executor:
            AgentEnvironment(runtime, config, executor, clock))

    run = make_run()
    try:
        run.start()
        assert run.run_dir == config.run.output_dir
    finally:
        run.stop()
    original = (config.run.output_dir / "decisions.jsonl").read_bytes()
    with pytest.raises(FileExistsError):
        make_run().start()
    assert (config.run.output_dir / "decisions.jsonl").read_bytes() == original


def test_public_events_share_one_cross_life_clock_without_mutating_telemetry():
    raw = (
        {"event_type": "event", "device": "button", "trigger_function": "OnPressed",
         "life_time": 9.0, "game_time": 9.0},
        {"event_type": "player_death", "life_time": 10.0, "game_time": 10.0},
        {"event_type": "event", "device": "button", "trigger_function": "OnPressed",
         "life_time": 1.0, "game_time": 11.0},
    )
    before = json.dumps(raw)
    events = public_events(raw)
    assert [event["game_time_seconds"] for event in events] == [9.0, 10.0, 11.0]
    assert all("life_time" not in event and "life_time_seconds" not in event
               for event in events)
    assert json.dumps(raw) == before


@pytest.mark.parametrize("size, expected", [((426, 240), [426, 240]),
                                           ((852, 480), [852, 480]),
                                           ((640, 360), [640, 360]),
                                           (None, [852, 480])])
def test_fixed_calibration_matches_model_images_and_is_absent_from_frame_json(size, expected):
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_observation_protocol

    config = ObservationConfig(perception=True, geometry_3d=True,
                               stable_object_ids=True, obs_image_size=size)
    prepared = AgentObservationBoundary(config, map_id="map").prepare(
        observation(segmentation=boxes("cube")))
    payload = agent_message_payload(prepared)
    prompt = build_observation_protocol(PromptPolicy.from_observation(config))
    assert f"image_size=[{expected[0]},{expected[1]}]" in prompt
    assert "horizontal_fov_degrees=106.260205" in prompt
    assert "vertical_fov_degrees=73.739795" in prompt
    assert "Source unit" in prompt and "camera-to-world" in prompt
    encoded = json.dumps(payload)
    for key in ("image_size", "horizontal_fov_degrees", "vertical_fov_degrees",
                "annotation_type", "coordinate_frame", "head_pose_frame",
                "player_velocity_frame", "length_unit", "time_unit"):
        assert f'"{key}"' not in encoded
    assert "bbox_2d" in encoded and "bbox_3d" in encoded
    assert "player_velocity" in encoded and "remaining_seconds" in payload
    assert payload["images"][-1]["env_step"] == prepared.env_step


def observation(**kwargs):
    values = dict(image=np.zeros((8, 12, 3), dtype=np.uint8), agent_step=0,
                  env_step=0, elapsed_seconds=0, remaining_seconds=600)
    return AgentObservation(**{**values, **kwargs})


@pytest.mark.parametrize("limit, used, expected", [
    (3, 0, 3), (3, 2, 1), (3, 4, 0), (None, 4, None),
])
def test_observation_reports_remaining_interactions(tmp_path, limit, used, expected):
    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, max_interactions=limit))
    clock = Clock()
    run = ExpRunner(Runtime(), config, agent=lambda obs: None, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        for _ in range(used):
            run._record_model_trace({"type": "model_request"})
            run._record_model_trace({"type": "model_error", "error_type": "APIConnectionError"})
            run._record_model_trace({"type": "model_request"})
            run._record_model_trace({"type": "model_response"})
        run.interaction_count = used
        obs = run._observe()
        assert obs.remaining_interactions == expected
        assert agent_message_payload(obs)["remaining_interactions"] == expected
        assert "remaining_model_calls" not in agent_message_payload(obs)
    finally:
        run.stop()


def boxes(*identities, obs_id="frame-1"):
    return {"obs_id": obs_id, "image_size": [12, 8],
        "head_pose": {"position": [10, 20, 64], "forward": [1, 0, 0], "up": [0, 0, 1]},
        "player_velocity": [0, 0, 0],
        "horizontal_fov_degrees": 106.260205,
        "vertical_fov_degrees": 83.267079,
        "objects": [
        {"bbox_label": index, "_identity": identity,
         "entity_info": {"targetname": "plane_near_exit" if index == 1 else f"other_object_{index}", "entity_index": index,
                         "prop_class": "prop_weighted_cube", "semantic_class": "weighted_cube"},
         "bbox_2d": [0.1, 0.2, 0.4, 0.5], "segments": [["private_geometry"]],
         "bbox_3d": {"center": [100, 20, 30],
                     "half_axes": [[10, 0, 0], [0, 10, 0], [0, 0, 10]]}}
        for index, identity in enumerate(identities, 1)
    ]}


@pytest.mark.parametrize("forward,up", [
    ([1, 0, 0], [0, 0, 1]),
    ([0, 1, 0], [0, 0, 1]),
    ([0, 0.6, -0.8], [0, 0.8, 0.6]),
])
def test_visible_world_geometry_and_velocity_do_not_change_with_view_orientation(forward, up):
    raw = boxes("cube")
    raw["head_pose"] = {"position": [10, 20, 30], "forward": forward, "up": up}
    raw["objects"][0]["bbox_3d"]["center"] = [13, 27, 35]
    raw["player_velocity"] = [4, 5, 6]
    prepared = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True)).prepare(
        observation(segmentation=raw))
    assert prepared.segmentation["objects"][0]["bbox_3d"] == {
        "center": [13, 27, 35], "half_axes": [[10, 0, 0], [0, 10, 0], [0, 0, 10]]}
    proprioception = prepared.perception["proprioception"]
    assert proprioception["player_velocity"] == [4, 5, 6]
    np.testing.assert_allclose(prepared.head_pose["left"], np.cross(up, forward))
    assert "coordinate_frame" not in prepared.perception["exteroception"]
    # Public annotations and the private controller sidecar share a world frame.
    assert raw["objects"][0]["bbox_3d"]["center"] == [13, 27, 35]


@pytest.mark.parametrize("forward,up", [
    ([1, 0, 0], [0, 0, 1]),
    ([0, 1, 0], [0, 0, 1]),
    ([0, 0.6, -0.8], [0, 0.8, 0.6]),
])
def test_compact_camera_to_world_pose_matches_image_projection(forward, up):
    from pbench.control.perception.projection import Camera

    raw = boxes()
    raw["head_pose"] = {"position": [10, 20, 30], "forward": forward, "up": up}
    prepared = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True)).prepare(
        observation(segmentation=raw))
    pose = prepared.head_pose
    right = -np.array(pose["left"])
    rotation = np.column_stack((pose["forward"], pose["left"], pose["up"]))
    assert np.linalg.det(rotation) == pytest.approx(1)
    np.testing.assert_allclose(rotation.T @ rotation, np.eye(3), atol=1e-6)
    camera = Camera.from_payload({"eye": pose["position"], "forward": pose["forward"],
                                  "right": right, "up": pose["up"], "fov": 90}, aspect=1)
    # FLU +X is depth; positive Y/Z project toward the image's left/top.
    for camera_point in ([100, 0, 0], [100, 20, 0], [100, 0, 20]):
        world_point = np.array(pose["position"]) + rotation @ camera_point
        bounds = camera.project_bounds([tuple(world_point)] * 8)
        assert bounds is not None
        assert bounds[:2] == pytest.approx((0.5 - camera_point[1] / 200,
                                           0.5 - camera_point[2] / 200))


def test_world_coordinates_do_not_publish_hidden_registry_objects_in_main():
    raw = boxes("visible")
    raw["_identity_registry"] = [{"targetname": "hidden-private", "entity_index": 99,
                                 "prop_class": "prop_weighted_cube", "_identity": "hidden"}]
    raw["layout_3d"] = _plan_layout(("hidden-private", 99, "prop_weighted_cube", "weighted_cube"))
    boundary = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True,
                                                        stable_object_ids=True), map_id="map")
    payload = observation_payload(boundary.prepare(observation(segmentation=raw)))
    assert len(payload["perception"]["exteroception"]["objects"]) == 1
    hidden_id = make_object_id("map", "hidden-private", 99, "prop_weighted_cube")
    assert hidden_id not in json.dumps(payload)
    assert "layout_3d" not in payload
    assert "hidden-private" not in json.dumps(payload)


@pytest.mark.parametrize("layout", [False, True])
def test_global_events_do_not_wait_for_sighting_or_replay_on_sighting(layout):
    config = ObservationConfig(perception=True, geometry_3d=True, stable_object_ids=True, layout_3d=layout)
    boundary = AgentObservationBoundary(config, map_id="map")
    raw = boxes("cube")
    if layout:
        raw["layout_3d"] = _plan_layout(("plane_near_exit", 1, "prop_weighted_cube", "weighted_cube"))
    event = {"event_type": "event", "device": "cube", "instance_uid": "cube", "trigger_function": "OnUsed"}
    hidden = boxes()
    hidden["_identity_registry"] = [{"targetname": "plane_near_exit", "entity_index": 1,
                                     "prop_class": "prop_weighted_cube", "_identity": "cube"}]
    if layout:
        hidden["layout_3d"] = raw["layout_3d"]
    expected = ({"event_type": "event", "device": "cube", "event_name": "OnUsed"},)
    first = boundary.prepare(observation(segmentation=hidden, new_events=(event,)))
    assert first.new_events == expected
    # Seeing an object later does not replay the prior delta or bind its ID.
    assert boundary.prepare(observation(segmentation=raw)).new_events == ()
    second = boundary.prepare(observation(segmentation=hidden, life_id=1, new_events=(event,)))
    assert second.new_events == expected
    fresh = AgentObservationBoundary(config, map_id="map").prepare(
        observation(segmentation=hidden, new_events=(event,)))
    assert fresh.new_events == expected


@pytest.mark.parametrize("track", ["A", "B", "C", "C-Ego"])
def test_all_tracks_receive_the_same_unseen_anonymous_events(track):
    config = ObservationConfig(perception=True, geometry_3d=True, stable_object_ids=True,
                               layout_3d=track != "A", solution_plan=track in {"C", "C-Ego"})
    boundary = AgentObservationBoundary(config, map_id="map", map_spec=_plan_map_spec("use {cube}"))
    raw = boxes()
    if config.layout_3d:
        raw["layout_3d"] = _plan_layout(("cube-private", 1, "prop_weighted_cube", "weighted_cube"))
    event = {"event_type": "event", "device": "cube", "trigger_entity": "cube-private",
             "trigger_function": "OnPlayerPickup", "life_time": 1.2, "game_time": 3.4,
             "obj_global_id": "injected-id", "grounding_status": "grounded",
             "classname": "prop_weighted_cube", "semantic_class": "weighted_cube",
             "position": [1, 2, 3], "bbox_3d": {"secret": True},
             "private_relations": {"source": "button-private"}}
    result = boundary.prepare(observation(segmentation=raw, new_events=(event,)))
    assert result.new_events == ({"event_type": "event", "device": "cube",
                                  "event_name": "OnPlayerPickup",
                                  "game_time_seconds": 3.4},)
    # Sanitization must not alter private telemetry used by recording/scoring.
    assert event["obj_global_id"] == "injected-id"
    assert event["private_relations"] == {"source": "button-private"}


def test_checkpoint_is_filtered_from_visible_and_global_channels_without_solution():
    boundary = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True,
                                                        stable_object_ids=True, layout_3d=True), map_id="map")
    prepared = boundary.prepare(observation(segmentation=_layout_segmentation()))
    assert prepared.segmentation["objects"] == []
    assert "checkpoint_volume" not in json.dumps(observation_payload(prepared))


def test_perception_exposes_only_public_geometry_and_omits_it_when_disabled():
    raw = boxes("one")
    raw["head_pose"]["private"] = "secret"
    raw["objects"][0]["bbox_3d"]["private"] = "secret"
    prepared = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True)).prepare(
        observation(segmentation=raw))
    payload = observation_payload(prepared)
    assert payload["perception"]["proprioception"]["camera_pose"]["position"] == [10, 20, 64]
    assert "horizontal_fov_degrees" not in payload["perception"]["proprioception"]
    assert "vertical_fov_degrees" not in payload["perception"]["proprioception"]
    assert "head_pose" not in payload
    assert payload["perception"]["exteroception"]["objects"][0]["bbox_3d"]["center"] == [100, 20, 30]
    assert "secret" not in json.dumps(payload)
    assert "obj_global_id" not in payload["perception"]["exteroception"]["objects"][0]
    disabled = AgentObservationBoundary(ObservationConfig()).prepare(prepared)
    assert disabled.head_pose is None
    assert "head_pose" not in observation_payload(disabled)
    assert "perception" not in observation_payload(disabled)


def test_perception_keeps_pre_entrance_door_and_rounds_bbox_2d():
    raw = boxes("one", "two")
    raw["objects"][0]["entity_info"].update(
        prop_class="prop_testchamber_door", targetname="@entrance_airlock_door",
        semantic_class="pre_entrance_door")
    raw["objects"][1]["bbox_2d"] = [0.12345678, 0.23456789, 0.678901234, 0.987654321]
    prepared = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True)).prepare(
        observation(segmentation=raw))
    objects = prepared.perception["exteroception"]["objects"]
    assert len(objects) == 2 and all("bbox_label" not in obj for obj in objects)
    assert objects[0]["semantic_class"] == "pre_entrance_door"
    assert objects[1]["semantic_class"] == "weighted_cube"
    assert objects[1]["bbox_2d"] == [0.123, 0.235, 0.679, 0.988]


@pytest.mark.parametrize("missing", [
    "head_pose", "player_velocity", "horizontal_fov_degrees", "vertical_fov_degrees", "bbox_3d",
])
def test_perception_rejects_incomplete_geometry(missing):
    raw = boxes("one")
    # Only bbox_3d lives on the object; every other key is segmentation-root.
    del (raw["objects"][0] if missing == "bbox_3d" else raw)[missing]
    with pytest.raises(RuntimeError, match=missing):
        AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True)).prepare(
            observation(segmentation=raw))


def test_3d_bbox_mode_exposes_only_normalized_public_projection_segments():
    raw = boxes("one")
    raw["objects"][0]["segments"] = [
        [[0.1, 0.2], [0.4, 0.2]],
        [[0.4, 0.2], [0.4, 0.5]],
    ]
    prepared = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, bbox_render_mode="3d",
    )).prepare(observation(segmentation=raw))
    public = prepared.perception["exteroception"]["objects"][0]

    assert public["bbox_3d_segments"] == raw["objects"][0]["segments"]
    assert "segments" not in public
    assert prepared.policy["bbox_render_mode"] == "3d"


def test_model_payload_strips_render_only_segments_everywhere():
    raw = boxes("one", obs_id="s0")
    raw["objects"][0]["segments"] = [[[0.1, 0.2], [0.4, 0.5]]]

    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, bbox_render_mode="3d"))
    first = boundary.prepare(observation(segmentation=raw))

    logged = observation_payload(first)
    assert "bbox_3d_segments" in logged["perception"]["exteroception"]["objects"][0]
    message = agent_message_payload(first)
    assert "bbox_3d_segments" not in json.dumps(message)
    current = message["perception"]["exteroception"]["objects"][0]
    assert current["bbox_2d"] == [0.1, 0.2, 0.4, 0.5]
    assert current["bbox_3d"]["center"] == [100, 20, 30]
    assert "last_actions" not in message

    boundary.record_action(first, Action("wait", {"seconds": 1}), None)
    second = boundary.prepare(observation(segmentation=raw, env_step=1))
    assert second.last_actions[0]["action"]["name"] == "wait"
    assert "bbox_3d_segments" not in json.dumps(agent_message_payload(second))
    assert "bbox_3d_segments" in observation_payload(second)["perception"]["exteroception"]["objects"][0]


@pytest.mark.parametrize("segments", [None, [[[-0.1, 0], [0.5, 0.5]]], [[[0, 0]]]])
def test_3d_bbox_mode_rejects_invalid_projection_segments(segments):
    raw = boxes("one")
    raw["objects"][0]["segments"] = segments
    with pytest.raises(RuntimeError, match="segment|endpoint"):
        AgentObservationBoundary(ObservationConfig(
            perception=True, geometry_3d=True, bbox_render_mode="3d",
        )).prepare(observation(segmentation=raw))


def test_agent_receives_rgb_frames_only_without_semantic_overlay():
    import base64
    import cv2
    calls = []
    def decode(url):
        payload = base64.b64decode(url.split(",", 1)[1])
        return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
    def llm(**kwargs):
        calls.append((json.loads(kwargs["user_prompt"]),
                      [decode(url) for url in kwargs["user_images"]]))
        return {"actions": [{"name": "wait", "arguments": {"seconds": 1}}],
                "memory": {"text": "cube visible at spawn", "images": [
                    {"life_id": 0, "env_step": 0, "note": "spawn view"}]}}
    boundary = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True,
                                                         stable_object_ids=True),
                                        map_id="test/map")
    raw = boxes("one", obs_id="first")
    first = boundary.prepare(observation(segmentation=raw, game_time_seconds=1.5,
                                         image=np.zeros((100, 120, 3), dtype=np.uint8)))
    boundary.record_action(first, Action("wait", {"seconds": 1}), None)
    second = boundary.prepare(observation(segmentation=boxes("one", obs_id="second"),
                                          env_step=1, game_time_seconds=4.25,
                                          image=np.full((100, 120, 3), 40, dtype=np.uint8)))
    harness = BaselineHarness(NativeAgent(llm_callable=llm))
    harness(first)
    harness(second)
    payload, images = calls[-1]
    assert payload["memory"] == {"text": "cube visible at spawn",
                                 "images": [{"life_id": 0, "env_step": 0, "note": "spawn view"}]}
    assert payload["images"] == [
        {"life_id": 0, "env_step": 0, "game_time_seconds": 1.5,
         "note": "spawn view",
         "camera_pose": first.perception["proprioception"]["camera_pose"]},
        {"life_id": 0, "env_step": 1, "game_time_seconds": 4.25},
    ]
    # Every attachment is a plain labeled RGB frame: the archived memory
    # frame first, then the current frame; no semantic overlay is attached.
    # Payloads are JPEG, so allow small codec-level drift around exact values.
    assert len(images) == 2
    assert [image.shape for image in images] == [(240, 426, 3), (480, 852, 3)]
    # Skip the proportional metadata band and its JPEG block boundary.
    content_start = int(np.ceil(images[0].shape[0] * 0.12 / 8)) * 8 + 8
    assert (images[0][content_start:] <= 2).all()
    current_content_start = int(np.ceil(images[1].shape[0] * 0.12 / 8)) * 8 + 8
    assert np.abs(images[1][current_content_start:].astype(int) - 40).max() <= 2
    assert images[0][:30].max() > 10
    assert np.abs(images[1][:30].astype(int) - 40).max() > 4
    assert not first.image.any() and (second.image == 40).all()
    public = second.perception["exteroception"]["objects"][0]
    assert "bbox_label" not in public
    assert "bbox_color_rgb" not in public
    assert "obj_global_id" in public and "persistent_id" not in public
    from pbench.control.perception.rendering import draw_frame_label
    expected = draw_frame_label(
        second.image[:, :, ::-1], **second.frame_ref,
        game_time_seconds=second.game_time_seconds,
    )
    assert np.abs(images[1].astype(int) - expected.astype(int)).max() <= 20


def test_telemetry_is_filtered_from_every_public_channel():
    events = (
        {"event_type": "progress", "progress_id": "secret", "effort": {"path_integral": 123}},
        {"event_type": "predicate", "predicate_name": "IsHeld"},
        {"event_type": "trigger", "trigger_entity": "secret"},
        {"event_type": "future_telemetry", "answer": "secret"},
        {"event_type": "event", "device": "portal", "trigger_function": "OnPlacedSuccessfully",
         "trigger_entity": "plane_near_exit", "portal_color": "blue", "game_time": 2,
         "private_relations": {"placed_on_planes": ["plane_near_exit"]},
         "effort": {"secret": 1}, "agent_time_before_event": 999},
    )
    assert len(public_events(events)) == 1
    policy = AgentObservationBoundary(ObservationConfig(event_feedback=True, perception=True, geometry_3d=True))
    policy.prepare(observation(segmentation=boxes("uid-1")))
    obs = policy.prepare(observation(new_events=events, segmentation=boxes("uid-1"),
                                     console_delta="private console", seen_objects=("plane_near_exit",),
                                     predicate_history=events, progress_history=events))
    text = json.dumps(observation_payload(obs))
    for hidden in ("secret", "plane_near_exit", "private", "effort", "agent_time_before_event",
                   "progress_id", "predicate", "entity_index", "_identity", "prop_class"):
        assert hidden not in text
    assert "OnPlacedSuccessfully" in text
    assert obs.console_delta == "" and obs.predicate_history == ()


def test_ids_are_attribute_derived_across_visibility_lives_and_instance_uids():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    first = boundary.prepare(observation(segmentation=boxes("handle-1", "handle-2")))
    ids = [item["obj_global_id"] for item in first.segmentation["objects"]]
    assert len(set(ids)) == 2  # Simultaneous logical objects have distinct names.
    again = boundary.prepare(observation(env_step=2, segmentation=boxes("handle-1")))
    assert again.segmentation["objects"][0]["obj_global_id"] == ids[0]
    respawned = boxes("handle-3")
    respawned["objects"][0]["entity_info"]["entity_index"] = 999
    spawned = boundary.prepare(observation(env_step=3, segmentation=respawned))
    assert spawned.segmentation["objects"][0]["obj_global_id"] != ids[0]
    assert spawned.segmentation["objects"][0]["obj_global_id"] == make_object_id(
        "test/map", "plane_near_exit", 999, "prop_weighted_cube")
    next_life = boundary.prepare(observation(life_id=1, segmentation=boxes("handle-1")))
    assert next_life.segmentation["objects"][0]["obj_global_id"] == ids[0]
    assert ids[0] == make_object_id(
        "test/map", "plane_near_exit", 1, "prop_weighted_cube",
    )


def test_object_id_includes_names_and_indexes_and_uses_eight_hex_digits():
    first = make_object_id("map", None, 7, "projected_wall_entity")
    assert first == make_object_id("map", None, 7, "projected_wall_entity")
    assert first != make_object_id("map", "bridge", 7, "projected_wall_entity")
    assert first != make_object_id("map", None, 8, "projected_wall_entity")
    named = make_object_id("map", "volume", None, "pbench_volume")
    assert len(named) == 8 and all(char in "0123456789abcdef" for char in named)
    assert named != make_object_id("map", "volume", 999, "pbench_volume")
    assert named != make_object_id("other-map", "volume", 999, "pbench_volume")
    assert named != make_object_id("map", "volume", 999, "prop_weighted_cube")
    assert first == make_object_id("map", "", 7, "projected_wall_entity")
    with pytest.raises(RuntimeError, match="requires targetname or entity_index"):
        make_object_id("map", None, None, "prop_weighted_cube")


def test_seen_offscreen_events_remain_anonymous_with_stable_perception_ids():
    boundary = AgentObservationBoundary(ObservationConfig(
        event_feedback=True,
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    first = boundary.prepare(observation(segmentation=boxes("handle-1")))
    obj_global_id = first.segmentation["objects"][0]["obj_global_id"]
    raw_event = {
        "event_type": "event",
        "device": "button",
        "trigger_entity": "plane_near_exit",
        "trigger_function": "OnPressed",
        "instance_uid": "handle-1",
        "game_time": 2.0,
    }

    hidden = boundary.prepare(observation(
        env_step=1, segmentation=boxes(), new_events=(raw_event,),
    ))

    assert hidden.new_events == ({
        "event_type": "event",
        "device": "button",
        "event_name": "OnPressed",
        "game_time_seconds": 2.0,
    },)
    assert "trigger_entity" not in json.dumps(observation_payload(hidden))
    assert "instance_uid" not in json.dumps(observation_payload(hidden))
    assert obj_global_id not in json.dumps(hidden.new_events)


@pytest.mark.parametrize("ids", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_event_anonymity_is_independent_of_stable_object_ids(ids, enabled):
    config = ObservationConfig(perception=True, geometry_3d=True,
        stable_object_ids=ids, event_feedback=enabled)
    config.validate_agent_policy()
    boundary = AgentObservationBoundary(config, map_id="test/map")
    boundary.prepare(observation(segmentation=boxes("one")))
    result = boundary.prepare(observation(segmentation=boxes("one"), new_events=({
        "event_type": "event", "device": "cube", "instance_uid": "one",
        "trigger_entity": "plane_near_exit", "trigger_function": "OnUsed",
    },)))
    if not enabled:
        assert result.new_events == ()
        assert "event_feedback" not in observation_payload(result)
    else:
        assert result.new_events == ({
            "event_type": "event", "device": "cube", "event_name": "OnUsed",
        },)


def test_partial_event_identity_does_not_add_object_id_or_class():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    boundary.prepare(observation(segmentation=boxes("one")))
    event = {"event_type": "event", "device": "cube", "trigger_entity": "plane_near_exit",
             "trigger_function": "OnUsed"}
    second = boundary.prepare(observation(segmentation=boxes(), new_events=(event,)))
    public = second.new_events[0]
    assert public == {"event_type": "event", "device": "cube", "event_name": "OnUsed"}


def test_unseen_event_is_delivered_without_leaking_engine_name():
    boundary = AgentObservationBoundary(ObservationConfig(
        event_feedback=True,
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    raw_event = {
        "event_type": "event",
        "device": "button",
        "trigger_entity": "never-observed-private-name",
        "trigger_function": "OnPressed",
    }

    result = boundary.prepare(observation(
        segmentation=boxes(), new_events=(raw_event,),
    ))

    assert result.new_events == ({"event_type": "event", "device": "button",
                                  "event_name": "OnPressed"},)
    assert "never-observed-private-name" not in json.dumps(observation_payload(result))


def test_runtime_entity_event_keeps_family_but_not_fixed_identity_slots():
    boundary = AgentObservationBoundary(ObservationConfig(
        event_feedback=True,
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    visible = boxes("bridge")
    visible["objects"][0]["entity_info"].update(targetname=None, entity_index=417,
        prop_class="projected_wall_entity", semantic_class="light_bridge")
    boundary.prepare(observation(segmentation=visible))
    raw_event = {
        "event_type": "event",
        "device": "light_bridge",
        "trigger_entity": "",
        "trigger_entity_index": 417,
        "trigger_prop_class": "projected_wall_entity",
        "trigger_function": "OnCreated",
    }

    result = boundary.prepare(observation(
        segmentation=boxes(), new_events=(raw_event,),
    ))

    assert result.new_events == ({"event_type": "event", "device": "light_bridge",
                                  "event_name": "OnCreated"},)


def test_event_does_not_expose_targetname_refined_class():
    boundary = AgentObservationBoundary(ObservationConfig(
        event_feedback=True,
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    visible = boxes("dropper")
    visible["objects"][0]["entity_info"].update(
        targetname="cubedropper368468-cube_dropper_model", entity_index=None,
        prop_class="prop_dynamic", semantic_class="cube_dropper")
    boundary.prepare(observation(segmentation=visible))
    raw_event = {
        "event_type": "event",
        "device": "door",
        "trigger_entity": "cubedropper368468-cube_dropper_model",
        "trigger_prop_class": "prop_dynamic",
        "trigger_function": "OnFullyOpen",
    }

    result = boundary.prepare(observation(
        segmentation=boxes(), new_events=(raw_event,),
    ))

    public = result.new_events[0]
    assert public == {"event_type": "event", "device": "door", "event_name": "OnFullyOpen"}
    assert "cubedropper368468" not in json.dumps(observation_payload(result))


def test_global_event_delta_preserves_distinct_equal_events_and_player_feedback():
    boundary = AgentObservationBoundary(ObservationConfig(event_feedback=True))
    common = {"event_type": "event", "device": "button", "trigger_function": "OnPressed",
              "life_time": 2.0, "game_time": 4.0}
    death = {"event_type": "player_death", "life_time": 3.0, "game_time": 5.0,
             "trigger_entity": "private-player"}
    events = ({**common, "trigger_entity": "button-a"},
              {**common, "trigger_entity": "button-b"}, death,
              {"event_type": "seen", "seen_entity": "button-a"},
              {"event_type": "progress", "progress_id": 2},
              {"event_type": "predicate", "result": True},
              {"event_type": "trigger", "trigger_entity": "checkpoint-private"},
              {"event_type": "checkpoint_complete", "obj_global_id": "private"})
    result = boundary.prepare(observation(new_events=events))
    public_common = {"event_type": "event", "device": "button", "event_name": "OnPressed",
                     "game_time_seconds": 4.0}
    assert result.new_events == (public_common, public_common, {"event_type": "player_death",
                                                 "game_time_seconds": 5.0})
    # The channel works without perception, and history is never replayed.
    assert result.perception is None
    assert boundary.prepare(observation(env_step=1)).new_events == ()


def _plan_map_spec(plan):
    return {
        "entities": [
            {"name": "cube", "targetname": "cube-private",
             "classname": "prop_weighted_cube", "entity_index": 1},
            {"name": "button", "targetname": "button-private",
             "classname": "prop_floor_button", "entity_index": 2},
        ],
        "geometry": [],
        "plan": plan,
    }


def _plan_layout(*entries):
    """A minimal raw layout_3d payload for the entries the plan names."""
    return {
        "head_pose": {"position": [10, 20, 64], "forward": [1, 0, 0],
                      "up": [0, 0, 1]},
        "objects": [
            {"targetname": targetname, "entity_index": entity_index,
             "prop_class": prop_class, "model": None,
             "portal_pair_active": None, "semantic_class": semantic_class,
             "bbox_3d": {"center": [1, 2, 3],
                         "half_axes": [[2, 0, 0], [0, 2, 0], [0, 0, 2]]}}
            for targetname, entity_index, prop_class, semantic_class in entries
        ],
    }


def test_plan_grounds_placeholders_to_the_same_object_ids_as_perception():
    segmentation = boxes("cube-identity", "button-identity")
    segmentation["objects"][0]["entity_info"]["targetname"] = "cube-private"
    segmentation["objects"][1]["entity_info"]["targetname"] = "button-private"
    segmentation["objects"][1]["entity_info"]["prop_class"] = "prop_floor_button"
    segmentation["objects"][1]["entity_info"]["semantic_class"] = "floor_button"
    segmentation["layout_3d"] = _plan_layout(
        ("cube-private", 1, "prop_weighted_cube", "weighted_cube"),
        ("button-private", 2, "prop_floor_button", "floor_button"),
    )
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, layout_3d=True, stable_object_ids=True, solution_plan=True,
    ), map_id="test/map", map_spec=_plan_map_spec("put {cube} onto {button}"))

    result = boundary.prepare(observation(segmentation=segmentation))
    object_ids = [item["obj_global_id"] for item in result.segmentation["objects"]]

    assert result.solution_plan == f"put {{cube}}({object_ids[0]}) onto {{button}}({object_ids[1]})"
    # The parenthesized IDs name the same objects as the grounded layout.
    layout_ids = result.segmentation["layout_3d"]["objects"]
    assert set(object_ids) <= set(layout_ids)
    payload = observation_payload(result)
    assert payload["solution_plan"] == result.solution_plan
    serialized = json.dumps(payload)
    assert "cube-private" not in serialized and "button-private" not in serialized


@pytest.mark.parametrize("language, source_field", [("zh", "plan"), ("en", "plan_english")])
def test_solution_language_selects_and_grounds_only_requested_text(language, source_field):
    spec = _plan_map_spec("中文 {cube}")
    spec["plan_english"] = "Carry {cube}"
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, layout_3d=True, stable_object_ids=True,
        solution_plan=True, solution_language=language,
    ), map_id="test/map", map_spec=spec)

    segmentation = boxes()
    segmentation["layout_3d"] = _plan_layout(
        ("cube-private", 1, "prop_weighted_cube", "weighted_cube"),
    )
    result = boundary.prepare(observation(segmentation=segmentation))

    cube_id = make_object_id("test/map", "cube-private", 1, "prop_weighted_cube")
    assert result.solution_plan == spec[source_field].replace("{cube}", f"{{cube}}({cube_id})")
    assert observation_payload(result)["solution_plan"] == result.solution_plan
    assert "plan_english" not in observation_payload(result)


def test_english_plan_does_not_fall_back_to_chinese():
    with pytest.raises(RuntimeError, match="plan_english"):
        AgentObservationBoundary(ObservationConfig(
            perception=True, layout_3d=True, stable_object_ids=True,
            solution_plan=True, solution_language="en",
        ), map_id="test/map", map_spec=_plan_map_spec("中文 {cube}"))


@pytest.mark.parametrize("language", ["fr", "", None, ["en"]])
def test_solution_language_rejects_invalid_values(language):
    with pytest.raises(ValueError, match="solution_language"):
        ObservationConfig(solution_language=language).validate_agent_policy()


def test_plan_channel_requires_map_plan_text():
    with pytest.raises(RuntimeError, match="no plan text"):
        AgentObservationBoundary(ObservationConfig(
            perception=True, layout_3d=True, stable_object_ids=True, solution_plan=True,
        ), map_id="test/map", map_spec={"entities": [], "geometry": []})


def test_plan_channel_rejects_unknown_placeholders():
    with pytest.raises(RuntimeError, match="not a declared entity"):
        AgentObservationBoundary(ObservationConfig(
            perception=True, layout_3d=True, stable_object_ids=True, solution_plan=True,
        ), map_id="test/map",
            map_spec={"entities": [], "geometry": [], "plan": "use {ghost}"})


def test_plan_supports_stable_synthetic_volume_ids():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, layout_3d=True, stable_object_ids=True, solution_plan=True,
    ), map_id="test/map", map_spec={
        "entities": [],
        "geometry": [{"name": "volume", "targetname": "volume-private",
                      "classname": "pbench_volume"}],
        "plan": "reach {volume}",
    })
    segmentation = boxes()
    segmentation["layout_3d"] = _plan_layout(
        ("volume-private", None, "pbench_volume", "checkpoint_volume"))

    first = boundary.prepare(observation(segmentation=segmentation))
    second = boundary.prepare(
        observation(env_step=1, segmentation=segmentation))

    assert f"{{volume}}({make_object_id('test/map', 'volume-private', None, 'pbench_volume')})" \
        in first.solution_plan
    assert second.solution_plan == first.solution_plan


def test_visible_volume_box_shares_the_plan_object_id():
    segmentation = boxes("volume-identity")
    segmentation["objects"][0]["entity_info"] = {
        "targetname": "volume-private", "entity_index": None,
        "prop_class": "pbench_volume", "semantic_class": "checkpoint_volume",
    }
    segmentation["layout_3d"] = _plan_layout(
        ("volume-private", None, "pbench_volume", "checkpoint_volume"))
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, layout_3d=True, stable_object_ids=True, solution_plan=True,
    ), map_id="test/map", map_spec={
        "entities": [],
        "geometry": [{"name": "checkpoint", "targetname": "volume-private",
                      "classname": "pbench_volume"}],
        "plan": "pass through {checkpoint}",
    })

    result = boundary.prepare(observation(segmentation=segmentation))

    public_volume = result.segmentation["objects"][0]
    assert public_volume["obj_global_id"] == make_object_id(
        "test/map", "volume-private", None, "pbench_volume",
    )
    assert f"({public_volume['obj_global_id']})" in result.solution_plan


def _layout_segmentation():
    """One raw snapshot whose visible object also appears in the layout."""
    segmentation = boxes("volume-identity")
    segmentation["objects"][0]["entity_info"] = {
        "targetname": "volume-private", "entity_index": None,
        "prop_class": "pbench_volume", "semantic_class": "checkpoint_volume",
    }
    segmentation["layout_3d"] = {
        "head_pose": {"position": [10, 20, 64], "forward": [1, 0, 0],
                      "up": [0, 0, 1]},
        "objects": [
            {"targetname": "@exit_door", "entity_index": 34,
             "prop_class": "prop_testchamber_door", "model": "door.mdl",
             "portal_pair_active": None, "semantic_class": "exit_door",
             "bbox_3d": {"center": [1, 2, 3],
                         "half_axes": [[2, 0, 0], [0, 2, 0], [0, 0, 2]]}},
            {"targetname": "volume-private", "entity_index": None,
             "prop_class": "pbench_volume", "model": None,
             "portal_pair_active": None, "semantic_class": "checkpoint_volume",
             "bbox_3d": {"center": [5, 6, 7],
                         "half_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
            {"targetname": "@airlock", "entity_index": 9,
             "prop_class": "prop_testchamber_door", "model": "door.mdl",
             "portal_pair_active": None, "semantic_class": "pre_entrance_door",
             "bbox_3d": {"center": [8, 8, 8],
                         "half_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
            {"targetname": None, "entity_index": None,
             "prop_class": "barrier", "model": None,
             "portal_pair_active": None, "semantic_class": "barrier",
             "bbox_3d": {"center": [9, 9, 9],
                         "half_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}},
        ],
    }
    return segmentation


def test_layout_3d_publishes_grounded_boxes_and_shares_object_ids():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True, layout_3d=True, solution_plan=True,
    ), map_id="test/map", map_spec={"plan": "reach {volume}", "entities": [],
        "geometry": [{"name": "volume", "targetname": "volume-private", "classname": "pbench_volume"}]})

    prepared = boundary.prepare(observation(segmentation=_layout_segmentation()))

    layout = prepared.layout_3d
    assert set(layout) == {"objects"}
    assert "head_pose" not in layout
    assert prepared.perception["proprioception"]["camera_pose"]["position"] == [10, 20, 64]
    expected_ids = {
        make_object_id("test/map", "@exit_door", 34, "prop_testchamber_door"),
        make_object_id("test/map", "@airlock", 9, "prop_testchamber_door"),
        make_object_id("test/map", "volume-private", None, "pbench_volume"),
    }
    assert set(layout["objects"]) == expected_ids
    assert list(layout["objects"]) == sorted(layout["objects"])
    assert layout["objects"][make_object_id(
        "test/map", "volume-private", None, "pbench_volume",
    )] == {"semantic_class": "checkpoint_volume",
           "bbox_3d": {"center": [5, 6, 7],
                       "half_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}}
    # The layout is a top-level payload field, outside perception.
    payload = observation_payload(prepared)
    assert payload["layout_3d"]["objects"] == layout["objects"]
    assert "layout_3d" not in payload["perception"]["exteroception"]
    # The visible object and its layout entry share one persistent identity.
    assert prepared.segmentation["objects"][0]["obj_global_id"] in layout["objects"]
    # Engine identities never enter the public layout.
    assert "targetname" not in json.dumps(layout)
    assert "door.mdl" not in json.dumps(layout)


def test_layout_3d_stays_private_when_the_channel_is_disabled():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    prepared = boundary.prepare(observation(segmentation=_layout_segmentation()))
    payload = observation_payload(prepared)
    assert "layout_3d" not in payload
    assert "layout_3d" not in payload["perception"]["exteroception"]
    assert "layout_3d" not in json.dumps(agent_message_payload(prepared))


def test_layout_3d_survives_prepare_with_a_private_raw_sidecar_shape():
    # The raw layout may carry engine-only fields; only the documented public
    # subset is republished and deterministic across observations.
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True, layout_3d=True,
    ), map_id="test/map")
    first = boundary.prepare(observation(segmentation=_layout_segmentation()))
    second = boundary.prepare(observation(
        env_step=1, segmentation=_layout_segmentation()))
    assert (first.layout_3d["objects"]
            == second.layout_3d["objects"])


def test_stable_ids_do_not_require_vscript_instance_uid():
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True, stable_object_ids=True,
    ), map_id="test/map")
    segmentation = boxes("handle-1")
    del segmentation["objects"][0]["_identity"]

    result = boundary.prepare(observation(segmentation=segmentation))
    assert result.segmentation["objects"][0]["obj_global_id"] == make_object_id(
        "test/map", "plane_near_exit", 1, "prop_weighted_cube",
    )


def test_decisions_receive_last_action_and_memory_only():
    import base64
    import cv2
    calls = []
    action = Action("turn", {"direction": "right", "degrees": 20})
    memory_update = {"text": "turned right at entry",
                     "images": [{"life_id": 0, "env_step": 0, "note": "entry view"}]}
    def last_pixel(data_url):
        payload = base64.b64decode(data_url.split(",", 1)[1])
        frame = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        return int(frame[-1, -1, 0])
    def llm(**kwargs):
        kwargs["frame_values"] = [last_pixel(url) for url in kwargs["user_images"]]
        calls.append(kwargs)
        return {"observation": "", "reasoning": "", "actions": [{"name": action.name, "arguments": action.arguments}],
                "memory": memory_update}
    agent = NativeAgent(llm_callable=llm)
    harness = BaselineHarness(agent)
    boundary = AgentObservationBoundary(ObservationConfig())
    for step in range(3):
        obs = boundary.prepare(observation(env_step=step, game_time_seconds=step + 0.5,
                                           image=np.full((64, 96, 3), step * 80,
                                                         dtype=np.uint8)))
        result = harness(obs)
        assert list(result.actions.actions) == [action]
        boundary.record_action(
            obs, action, execution_outcome(action, ControlResult(True, "turned")))
        assert result.events[0]["report"]["update"] == "accepted"

    first_payload = json.loads(calls[0]["user_prompt"])
    assert "action_feedback" not in first_payload and "memory" not in first_payload
    assert first_payload["images"] == [
        {"life_id": 0, "env_step": 0, "game_time_seconds": 0.5}]

    payload = json.loads(calls[-1]["user_prompt"])
    assert "trajectory" not in payload
    assert payload["action_feedback"]["last_actions"] == [{
        "action": {"name": "turn",
                   "arguments": {"direction": "right", "degrees": 20}},
        "execution": {"status": "completed", "detail": "turned"}}]
    assert payload["memory"] == {"text": "turned right at entry",
                                 "images": [{"life_id": 0, "env_step": 0, "note": "entry view"}]}
    assert payload["images"] == [
        {"life_id": 0, "env_step": 0, "game_time_seconds": 0.5, "note": "entry view"},
        {"life_id": 0, "env_step": 2, "game_time_seconds": 2.5},
    ]
    assert "previous_action" not in payload
    assert not hasattr(agent, "history")
    # JPEG payloads survive in memory only; allow for codec-level value drift.
    assert len(calls[-1]["frame_values"]) == 2
    assert all(abs(value - expected) <= 4
               for value, expected in zip(calls[-1]["frame_values"], (0, 160)))
    for field in ("obs_id", "schema_version", "agent_step", "elapsed_seconds", "image_sha256",
                  "state_ref", "action_source"):
        assert f'"{field}"' not in calls[-1]["user_prompt"]
    assert "user_img_paths" not in calls[-1]
    assert calls[-1]["user_image_refs"] == [
        {"life_id": 0, "env_step": 0},
        {"life_id": 0, "env_step": 2},
    ]


@pytest.mark.parametrize("events_enabled,execution_enabled", [
    (False, False), (True, False), (False, True), (True, True)])
def test_last_execution_is_gated_and_respects_event_policy(events_enabled, execution_enabled):
    boundary = AgentObservationBoundary(ObservationConfig(
        event_feedback=events_enabled, execution_feedback=execution_enabled))
    first = boundary.prepare(observation(console_delta="private", predicate_history=({"answer": "secret"},)))
    assert first.last_actions is None
    action = Action("wait", {"seconds": 1})
    boundary.record_action(first, action, execution_outcome(action, ControlResult(True, "waited")))
    event = {"event_type": "event", "device": "Player", "trigger_function": "OnPressed",
             "trigger_entity": "secret"}
    second = boundary.prepare(observation(env_step=1, new_events=(event,)))
    last_actions = second.last_actions
    assert [record["action"]["name"] for record in last_actions] == [action.name]
    assert "secret" not in json.dumps(last_actions) and "private" not in json.dumps(last_actions)
    if execution_enabled:
        assert last_actions[0]["execution"] == {"status": "completed", "detail": "waited"}
    else:
        assert "execution" not in last_actions[0]
    payload = observation_payload(second)
    if events_enabled:
        assert payload["event_feedback"][0]["event_name"] == "OnPressed"
    else:
        assert "event_feedback" not in payload
    assert "perception" not in payload
    assert "object_memory" not in payload


@pytest.mark.parametrize("saved_image", [False, True])
def test_harness_archives_memory_frames_across_lives(tmp_path, saved_image):
    boundary = AgentObservationBoundary(ObservationConfig(
        perception=True, geometry_3d=True,
        stable_object_ids=True), map_id="test/map")
    first = boundary.prepare(observation(segmentation=boxes("one", obs_id="s0"),
                                         image=np.zeros((8, 12, 3), dtype=np.uint8)))
    if saved_image:
        import cv2
        archive_path = tmp_path / "saved-0.png"
        assert cv2.imwrite(str(archive_path), first.image)
        first = replace(first, image_path=str(archive_path))
    harness = BaselineHarness(NativeAgent(llm_callable=lambda **kwargs: {
        "actions": [{"name": "wait", "arguments": {"seconds": 1}}],
        "memory": {"text": "note", "images": [{"life_id": 0, "env_step": 0}]},
    }))
    harness(first)
    action = Action("wait", {"seconds": 1})
    boundary.record_action(first, action, None)
    if saved_image:
        archive_path.unlink()  # deleting audit storage cannot erase agent memory
    first.image[:] = 99
    first.segmentation["objects"][0]["bbox_3d"]["center"][0] = -999
    second = boundary.prepare(observation(segmentation=boxes(obs_id="s1"), env_step=1, life_id=1,
                                          image=np.full((8, 12, 3), 7, dtype=np.uint8)))
    assert second.last_actions[0]["action"]["name"] == "wait"
    assert "execution" not in second.last_actions[0]
    assert "state_ref" not in second.last_actions[0]

    harness(second)
    materialized = harness.last_model_observation.memory_images
    assert len(materialized) == 1
    assert not materialized[0]["image"].any()  # owned snapshot, independent of logging
    assert materialized[0]["game_time_seconds"] == first.game_time_seconds
    assert materialized[0]["camera_pose"] == first.perception["proprioception"]["camera_pose"]
    assert not hasattr(boundary, "frames")
    payload = observation_payload(harness.last_model_observation)
    assert payload["images"] == [
        {"life_id": 0, "env_step": 0, "game_time_seconds": 0.0,
         "camera_pose": first.perception["proprioception"]["camera_pose"]},
        {"life_id": 1, "env_step": 1, "game_time_seconds": 0.0},
    ]
    assert '"obs_id"' not in json.dumps(payload)


def test_pending_round_rejects_skipped_states_and_foreign_frames():
    boundary = AgentObservationBoundary(ObservationConfig())
    first = boundary.prepare(observation())
    action = Action("wait", {"seconds": 1})
    # Appending more actions for the same frame is one batch: allowed.
    boundary.record_action(first, action, None)
    boundary.record_action(first, Action("turn", {"direction": "right", "degrees": 5}), None)
    # Recording against a different frame before observing is a new round.
    other = replace(first, env_step=9)
    with pytest.raises(RuntimeError, match="observe the resulting state"):
        boundary.record_action(other, action, None)
    with pytest.raises(RuntimeError, match="exactly one execution round"):
        boundary.prepare(observation(env_step=2))
    completed = boundary.prepare(observation(env_step=1))
    assert [record["action"]["name"] for record in completed.last_actions] == [
        "wait", "turn"]
    assert boundary.prepare(observation(env_step=1, life_id=1)).last_actions is None


@pytest.mark.parametrize("supervised", [False, True])
@pytest.mark.parametrize("completed_actions", [0, 1])
def test_budget_expiring_during_observation_finishes_without_inference_error(
    tmp_path, supervised, completed_actions,
):
    runtime, clock = Runtime(), Clock()
    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, time_limit_seconds=5.0))
    calls = []

    class ExpiringEnvironment(AgentEnvironment):
        game_seconds = 0.0

        def game_time_seconds(self, *, refresh=False):
            return self.game_seconds

        def observe(self, **values):
            observation = super().observe(**values)
            # The captured observation can precede the deadline even though
            # the live game clock reaches it before the next inference.
            if self.step_count == completed_actions:
                self.game_seconds = config.run.time_limit_seconds
            return observation

        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.step_count += 1
            self.game_seconds += 1.0
            return self.executor.execute(action, remaining_seconds=remaining_seconds)

    def agent(observation):
        calls.append(observation)
        return Action("turn", {"direction": "right", "degrees": 10})

    def environment(runtime, config, executor):
        return ExpiringEnvironment(runtime, config, executor, clock)

    if supervised:
        run = ExpRunner(runtime, config, agent=agent, monotonic=clock,
                            agent_env_factory=environment, supervised=True)
        state = SupervisedRunState(run, runtime)
        run.start()
        while not run.is_finished:
            state.infer_action()
            if not run.is_finished:
                state.execute_action()
        summary = run.summary
        assert state.last_error is None
        assert run.pending_decision is None
        assert run.active_operation is None
    else:
        summary = run_experiment(runtime, config, agent=agent, monotonic=clock,
                                 agent_env_factory=environment)

    assert len(calls) == completed_actions
    assert summary["status"] == summary["stop_reason"] == "time_limit"
    assert summary["timed_out"] is True
    assert summary["error"] is None
    assert summary["agent_step"] == summary["env_step"] == completed_actions
    records = [json.loads(line) for line in Path(summary["log_path"]).read_text().splitlines()]
    assert not any(record["type"] == "agent_error" for record in records)
    assert sum(record["type"] == "run_end" for record in records) == 1
    assert sum(record["type"] == "agent_action" for record in records) == completed_actions


def test_multi_action_round_reports_the_skipped_tail(tmp_path):
    runtime, clock = Runtime(), Clock()

    class FlakyTurnController(Controller):
        def turn(self, direction, degrees):
            self.calls.append(("turn", direction, degrees))
            if direction == "left":
                return ControlResult(False, "turn level_view failed: view timed out")
            return ControlResult(True, "turned")

    class RoundEnvironment(AgentEnvironment):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.clock.now += 2.0
            self.step_count += 1
            return self.executor.execute(action, remaining_seconds=remaining_seconds)

    runtime.controller = FlakyTurnController(runtime.events)
    batch = ActionBatch((Action("turn", {"direction": "right", "degrees": 5}),
                         Action("turn", {"direction": "left", "degrees": 5}),
                         Action("wait", {"seconds": 0.1})))
    run = ExpRunner(runtime, make_config(tmp_path), agent=lambda _: batch, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        RoundEnvironment(runtime, config, executor, clock))
    run.start()
    run.infer_action()
    obs = run.execute_pending_action()
    assert obs is not None
    # One execution round: env_step advances by exactly one, not per action.
    assert obs.env_step == 1
    assert [record["action"]["name"] for record in obs.last_actions] == [
        "turn", "turn", "wait"]
    assert [record["execution"]["status"] for record in obs.last_actions] == [
        "completed", "error", "skipped"]
    assert obs.last_actions[2]["execution"]["detail"] == \
        "skipped due to previous failure"
    executed = next(item for item in SupervisedRunState(run, runtime).history()
                    if item["type"] == "action_result")
    assert len(executed["action"]["actions"]) == 3
    feedback = executed["action_feedback"]["last_actions"]
    assert len(executed["result"]) == 2 and len(feedback) == 3
    assert feedback[1]["execution"] == {
        "status": "error",
        "detail": "turn level_view failed: view timed out"}
    assert feedback[2]["execution"]["status"] == "skipped"
    assert executed["env_step"] == 1


def test_door_crossing_boundary_skips_tail_without_reporting_failure(tmp_path):
    runtime, clock = Runtime(), Clock()

    class DoorEnvironment(AgentEnvironment):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.step_count += 1
            return ControlResult(True, "attempted door crossing; observe again",
                                 requires_observation=True)

    batch = ActionBatch((Action("wait", {"seconds": 0.1}),
                         Action("turn", {"direction": "left", "degrees": 5})))
    run = ExpRunner(runtime, make_config(tmp_path), agent=lambda _: batch,
                        monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        DoorEnvironment(runtime, config, executor, clock))
    run.start()
    run.infer_action()
    obs = run.execute_pending_action()
    assert obs.env_step == 1
    assert [item["execution"]["status"] for item in obs.last_actions] == [
        "completed", "skipped"]
    assert "observe again after the door crossing attempt" in \
        obs.last_actions[1]["execution"]["detail"]


def test_rejected_decision_round_is_one_null_entry(tmp_path):
    runtime, clock = Runtime(), Clock()

    class FailingAgent:
        last_decision_error = ""

        def __call__(self, obs):
            self.last_decision_error = "actions[0]: 'portal_color' must be blue|orange"
            return None

        def reset(self):
            pass

    run = ExpRunner(runtime, make_config(tmp_path), agent=FailingAgent(),
                        monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
    run.start()
    run.infer_action()
    obs = run.execute_pending_action()
    assert obs is not None and obs.env_step == 1
    assert list(obs.last_actions) == [{
        "action": None,
        "execution": {"status": "rejected",
                             "detail": "invalid decision: actions[0]: "
                                       "'portal_color' must be blue|orange"}}]


def test_model_failure_propagates_without_disk_artifacts():
    images = []
    def fail(**kwargs):
        images.extend(kwargs["user_images"])
        raise RuntimeError("model unavailable")
    boundary = AgentObservationBoundary(ObservationConfig())
    first = boundary.prepare(observation())
    boundary.record_action(first, Action("wait", {"seconds": 1}), None)
    second = boundary.prepare(observation(env_step=1))
    with pytest.raises(RuntimeError, match="model unavailable"):
        NativeAgent(llm_callable=fail)(second)
    assert len(images) == 1
    assert images[0].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("value", [True, "20", float("nan"), float("inf"), -1, 181])
def test_action_schema_rejects_invalid_numbers(value):
    with pytest.raises((TypeError, ValueError)):
        Action("turn", {"direction": "right", "degrees": value}).validate()


def test_action_schema_accepts_a_full_about_face():
    Action("turn", {"direction": "left", "degrees": 180}).validate()


@pytest.mark.parametrize("arguments", [{"image_xy": [1.1, 0]}, {"image_xy": [0]},
                                       {"image_xy": [0, 1], "extra": 1}])
def test_image_action_schema_rejects_malformed_coordinates(arguments):
    with pytest.raises((TypeError, ValueError)):
        Action("aim_at_image_point", arguments).validate(allow_grounded=True)


def test_action_uses_canonical_timeout_and_rejects_unknown_fields():
    action = Action.from_value({"name": "move_to_image_point",
                                "arguments": {"image_xy": [0.5, 0.5]}})
    assert action.arguments["image_xy"] == [0.5, 0.5]
    action.validate(allow_grounded=True)
    with pytest.raises(ValueError):
        Action.from_value({"name": "wait", "arguments": {"seconds": 1}, "code": "invalid"})
    batch = ActionBatch.from_value({"action": {"name": "wait", "arguments": {"seconds": 1}}})
    assert len(batch.actions) == 1


@pytest.mark.parametrize("response", [
    {"actions": [{"name": "wait", "arguments": {"seconds": 1}}]},
    {"observation": "", "reasoning": "", "action": {"name": "wait", "arguments": {"seconds": 1}}},
])
def test_model_decision_requires_current_envelope(response):
    parsed, error = NativeAgent()._parse_decision(response)
    assert parsed is None and error


def test_native_accepts_bounded_action_lists_and_rejects_legacy_single():
    agent = NativeAgent()
    action = {"name": "wait", "arguments": {"seconds": 1}}
    parsed, error = agent._parse_decision({"observation": "", "reasoning": "", "actions": [action, action]})
    assert parsed is not None and error == "" and len(parsed.actions) == 2
    five = agent._parse_decision({"observation": "", "reasoning": "", "actions": [action] * 5})
    assert five[0] is not None and len(five[0].actions) == 5
    six = agent._parse_decision({"observation": "", "reasoning": "", "actions": [action] * 6})
    assert six[0] is None and "max_actions=5" in six[1]
    assert agent._parse_decision({"action": action})[0] is None
    assert agent._parse_decision({"observation": "", "reasoning": "", "actions": [action], "action": action})[0] is None
    sequence = {"name": "execute_input_sequence",
                "arguments": {"segments": [{"seconds": 0.1, "keys": ["w"]}]}}
    two = agent._parse_decision({"observation": "", "reasoning": "", "actions": [sequence, sequence]})
    assert two[0] is None and "unsupported action" in two[1]
    assert agent._parse_decision({"observation": "", "reasoning": "", "actions": [sequence]})[0] is None


@pytest.mark.parametrize("options", [dict(solution_plan=True),
                                    dict(stable_object_ids=True),
                                    dict(bbox_render_mode="wireframe"),
                                    dict(bbox_render_mode="3d")])
def test_unsupported_or_inconsistent_policy_is_rejected(options):
    with pytest.raises(ValueError):
        AgentObservationBoundary(ObservationConfig(**options))


def test_portal_effect_events_do_not_modify_last_action():
    action = Action("fire_portal_at", {"image_xy": [0.5, 0.5], "portal_color": "blue"})
    boundary = AgentObservationBoundary(ObservationConfig(event_feedback=True))
    obs = boundary.prepare(observation())
    assert obs.last_actions is None
    boundary.record_action(obs, action, execution_outcome(action, ControlResult(True, "fired")))
    event = {"event_type": "event", "device": "Player", "portal_color": "blue", "trigger_function": "OnPlacedSuccessfully"}
    after = boundary.prepare(observation(env_step=1, new_events=(event,)))
    # Effect confirmation stays an event-channel fact: the execution record
    # reports only the interface outcome, never a verified world effect.
    assert list(after.last_actions) == [{
        "action": {"name": "fire_portal_at",
                   "arguments": {"image_xy": [0.5, 0.5], "portal_color": "blue"}},
        "execution": {"status": "completed", "detail": "fired"}}]
    assert after.event_feedback[0]["event_name"] == "OnPlacedSuccessfully"
    # A later observation has no pending action: the channel is empty and
    # late events cannot retroactively verify anything.
    later = boundary.prepare(observation(env_step=2, new_events=(event,)))
    assert later.last_actions is None


def test_execution_outcome_classifies_rejected_error_and_completed():
    from pbench.control import InputSequenceResult
    action = Action("wait", {"seconds": 1})
    assert execution_outcome(action, ControlResult(True, "waited for 1.0s")) == {
        "status": "completed", "detail": "waited for 1.0s"}
    assert execution_outcome(action, ControlResult(False, "blue portal is unavailable")) == {
        "status": "error", "detail": "blue portal is unavailable"}
    assert execution_outcome(
        action, ControlResult(False, "invalid action: degrees must be <= 180", rejected=True),
    ) == {"status": "rejected", "detail": "invalid action: degrees must be <= 180"}
    sequence = Action("execute_input_sequence",
                      {"segments": [{"seconds": 0.2, "keys": ["w"]}] * 3})
    assert execution_outcome(sequence, InputSequenceResult(
        False, "player died", 2, 0.6, 0.45, True)) == {
        "status": "error", "detail": "player died after 2/3 segments"}
    assert execution_outcome(sequence, InputSequenceResult(
        True, "input sequence completed", 3, 0.6, 0.6, False)) == {
        "status": "completed", "detail": "input sequence completed"}


def test_rejected_decision_is_reported_as_null_action():
    boundary = AgentObservationBoundary(ObservationConfig())
    first = boundary.prepare(observation())
    boundary.record_decision_error(first, "actions[0]: 'portal_color' must be blue|orange")
    second = boundary.prepare(observation(env_step=1))
    assert list(second.last_actions) == [{
        "action": None,
        "execution": {"status": "rejected",
                             "detail": "invalid decision: actions[0]: "
                                       "'portal_color' must be blue|orange"}}]
    assert observation_payload(second)["action_feedback"]["last_actions"][0]["action"] is None
    # With execution feedback disabled a rejected decision has no public
    # content at all, so no record is staged.
    silent = AgentObservationBoundary(ObservationConfig(execution_feedback=False))
    first = silent.prepare(observation())
    silent.record_decision_error(first, "not json")
    assert silent.prepare(observation(env_step=1)).last_actions is None


def test_manual_actions_bind_observation_and_replay_after_new_view(tmp_path):
    runtime, clock = Runtime(), Clock()
    run = ExpRunner(runtime, make_config(tmp_path), agent=lambda _: None, supervised=True,
                        monotonic=clock, agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
    run.start()
    state = SupervisedRunState(run, runtime)
    payload = {"frame_ref": {"life_id": -1, "env_step": -1}, "actions": [{"name": "turn", "arguments": {"direction": "right", "degrees": 20}}]}
    with pytest.raises(ValueError, match="stale observation"):
        state.execute_selected(payload)
    assert runtime.controller.calls == [] and run.phase == "observation_ready"
    payload["frame_ref"] = run.current_observation.frame_ref
    state.execute_selected(payload)
    records = SupervisedRunState(run, runtime).history()
    executed = next(item for item in records if item["type"] == "action_result")
    assert executed["action_source"] == "manual"
    assert executed["frame_ref"] == payload["frame_ref"]
    assert executed["action_feedback"]["last_actions"][0]["execution"] == {
        "status": "completed", "detail": "turned"}
    assert run.summary["manual_action_count"] == 1 and not run.summary["autonomous"]
    assert len({item["record_id"] for item in records}) == len(records)
    assert state.history(after=records[-1]["record_id"]) == []


def test_model_audit_keeps_error_raw_response_and_key_free_config(tmp_path, monkeypatch):
    import openai
    from pbench.harnesses.common.model_client import call_llm
    runtime, clock = Runtime(), Clock()
    class Client:
        def __init__(self, **kwargs):
            self.http = kwargs["http_client"]
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def create(self, **kwargs):
            assert kwargs["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;")
            assert kwargs["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
            from tests.support.model_stream import completion
            return completion("not json")
        def close(self):
            self.http.close()
    monkeypatch.setattr(openai, "OpenAI", Client)
    agent = NativeAgent(llm_callable=call_llm, proxy_url=None, api_key="never-log-this-key",
                        max_retries=0, image_detail="low", base_url="https://openrouter.ai/api/v1",
                        prompt_cache={"type": "ephemeral", "ttl": "5m"})
    run = ExpRunner(runtime, make_config(tmp_path), agent=agent, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
    run.start()
    try:
        decision = run.infer_action()
        assert decision.action is None
        assert run.model_call_count == 1
        assert agent.last_decision_error == "invalid_json"
        records = SupervisedRunState(run, runtime).history()
        # Per-decision model_request records are no longer persisted (the
        # request is run_start's prompt plus the observation record, verbatim);
        # one key-free model_config record carries the sampling settings.
        assert not [item for item in records if item["type"] == "model_request"]
        model_config = next(item for item in records if item["type"] == "model_config")
        assert model_config["model"]["image_detail"] == "low"
        assert model_config["model"]["prompt_cache"] == {"type": "ephemeral", "ttl": "5m"}
        assert "model" in model_config and "api_key" not in json.dumps(model_config.get("model"))
        response = next(item for item in records if item["type"] == "model_error")
        assert response["raw_text"] == "not json"
        assert response["call_id"]
        assert not (run.run_dir / "model_images").exists()
        assert "never-log-this-key" not in json.dumps(records)
    finally:
        run.stop()


def test_decision_limit_ends_paused_no_action_loop_without_declaring_success(tmp_path):
    from pbench.experiments.runner import run_experiment
    runtime, clock = Runtime(), Clock()
    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, max_decisions=2))
    summary = run_experiment(runtime, config, agent=lambda _: None, monotonic=clock,
                             agent_env_factory=lambda runtime, config, executor:
                             AgentEnvironment(runtime, config, executor, clock))
    assert summary["stop_reason"] == "decision_limit"
    assert summary["agent_step"] == 2 and summary["env_step"] == 2
    assert not summary["completed"]


def test_replay_serves_history_and_rejects_all_post_operations(tmp_path):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen, Request
    from urllib.error import HTTPError
    from pbench.tools.supervise_baseline.replay import ReplayState, replay_handler

    records = [{"type": "run_start", "goal": "test"},
               {"type": "observation", "env_step": 0, "agent_step": 0}]
    (tmp_path / "decisions.jsonl").write_text("".join(json.dumps(item) + "\n" for item in records))
    state = ReplayState(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), replay_handler(state))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urlopen(url + "/api/history") as response:
            assert len(json.load(response)) == 2
        with urlopen(url + "/api/state") as response:
            assert json.load(response)["read_only"] is True
        for endpoint in ("infer-action", "execute-selected", "stop"):
            with pytest.raises(HTTPError) as error:
                urlopen(Request(url + "/api/" + endpoint, data=b"{}", method="POST"))
            assert error.value.code == 405
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_replay_default_port_is_stable():
    from pbench.tools.supervise_baseline.replay import build_parser

    replay_port = build_parser().parse_args(["run-dir"]).port

    assert replay_port == 8771


def test_replay_restores_current_perception_images(tmp_path):
    import cv2
    from pbench.tools.supervise_baseline.replay import ReplayState

    frame = np.zeros((80, 120, 3), dtype=np.uint8)
    path = tmp_path / "frame.png"
    assert cv2.imwrite(str(path), frame)
    record = {"type": "observation", "env_step": 0, "agent_step": 0,
              "obs_path": "frame.png", "life_id": 0, "perception": {"proprioception": {}, "exteroception": boxes("one")}}
    (tmp_path / "decisions.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    state = ReplayState(tmp_path)
    state.history()
    encoded = state.observation_image("0:0", segmentation=True)
    overlay = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert overlay.shape == frame.shape
    assert np.any(overlay != frame)


# --- Model-managed memory protocol ---

def test_memory_updates_are_validated_fail_soft():
    budget = MemoryBudget(max_chars=10, max_images=2)
    seen = {(0, 0), (0, 1), (1, 2)}
    previous = AgentMemory(text="keep", images=({"life_id": 0, "env_step": 0},))

    # Omitted or null keeps the previous notebook.
    memory, report = apply_memory_update(previous, None, budget, seen)
    assert memory is previous and report["update"] == "kept_previous"

    # Unknown root fields reject the whole update.
    memory, report = apply_memory_update(
        previous, {"text": "keep", "images": None, "junk": None}, budget, seen)
    assert memory is previous and report["update"] == "kept_previous"

    # Malformed shapes keep the previous notebook.
    for update in ("text", 42, {"text": 5}, {"images": "x"}):
        memory, report = apply_memory_update(previous, update, budget, seen)
        assert memory is previous and report["update"] == "kept_previous"
        assert report["errors"]

    # Accepted updates are repaired deterministically: text truncation,
    # unknown/duplicate/over-budget frame references dropped in order.
    update = {"text": "a" * 25,
              "images": [{"life_id": 0, "env_step": 0},
                         {"life_id": 9, "env_step": 9},
                         {"life_id": 0, "env_step": 0},
                         {"life_id": 0, "env_step": 1},
                         {"life_id": 1, "env_step": 2},
                         {"life_id": 0, "env_step": "x"}]}
    memory, report = apply_memory_update(AgentMemory(), update, budget, seen)
    assert report["update"] == "accepted"
    assert len(memory.text) == 10 and report["text_truncated_chars"] == 15
    assert [(item["life_id"], item["env_step"]) for item in memory.images] == [(0, 0), (0, 1)]
    assert [item["reason"] for item in report["dropped_images"]] == [
        "frame_not_available", "duplicate_frame_ref", "invalid_frame_ref", "over_budget"]

    # Unknown fields inside one image entry reject the whole update.
    update = {"images": [{"life_id": 0, "env_step": 0, "junk": 1}]}
    memory, report = apply_memory_update(previous, update, budget, seen)
    assert memory is previous and report["update"] == "kept_previous"

    # Notes are truncated and omitted when empty; empty notebooks are absent.
    update = {"text": "note", "images": [{"life_id": 0, "env_step": 0, "note": "x" * 300}]}
    memory, _report = apply_memory_update(AgentMemory(), update, MemoryBudget(), seen)
    assert len(memory.images[0]["note"]) == 160
    update = {"text": "", "images": [{"life_id": 0, "env_step": 0, "note": ""}]}
    memory, _report = apply_memory_update(AgentMemory(), update, MemoryBudget(), seen)
    assert memory.public_payload() == {"text": "", "images": [{"life_id": 0, "env_step": 0}]}
    assert AgentMemory().public_payload() is None

    # A disabled channel always holds the empty notebook.
    memory, report = apply_memory_update(previous, {"text": "x"}, MemoryBudget(enabled=False), seen)
    assert memory == AgentMemory() and report["update"] == "kept_previous"


def test_memory_update_never_voids_the_action_and_schema_allows_memory():
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    from pbench.control.actions import validate_json
    frame = observation(image=np.zeros((8, 12, 3), dtype=np.uint8))
    agent = NativeAgent(llm_callable=lambda **kwargs: {"observation": "", "reasoning": "",
        "actions": [{"name": "wait", "arguments": {"seconds": 1}}],
        "memory": {"text": "ok", "images": [{"life_id": 0, "env_step": 3, "note": "v"}]},
    })
    action = agent(frame)
    assert action.actions[0].name == "wait"
    assert agent.last_decision_error == ""
    assert agent.last_memory_update == {"text": "ok",
                                        "images": [{"life_id": 0, "env_step": 3, "note": "v"}]}

    # A wrongly-typed notebook still yields the action; only the update is
    # discarded downstream.
    agent = NativeAgent(llm_callable=lambda **kwargs: {"observation": "", "reasoning": "",
        "actions": [{"name": "wait", "arguments": {"seconds": 1}}], "memory": "garbage",
    })
    assert agent(observation(image=np.zeros((8, 12, 3), dtype=np.uint8))).actions[0].name == "wait"
    assert agent.last_memory_update == "garbage"

    response = {"observation": "o", "reasoning": "r",
                "actions": [{"name": "wait", "arguments": {"seconds": 1}}],
                "memory": {"text": "t", "images": [{"life_id": 0, "env_step": 0}]}}
    validate_json(response, decision_schema())
    with pytest.raises(ValueError):
        validate_json({**response, "memory": {"text": "t", "unknown": 1}},
                      decision_schema())
    with pytest.raises(ValueError):
        validate_json({key: item for key, item in response.items()
                       if key not in ("observation", "reasoning")},
                      decision_schema())


def test_memory_protocol_prompt_states_the_amnesia_contract_and_budget():
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt
    prompt = build_agent_system_prompt(memory_budget=MemoryBudget(
        enabled=True, max_chars=1234, max_images=5))
    assert "no memory between decisions" in prompt
    assert "1234 characters" in prompt and "At most 5" in prompt
    disabled = build_agent_system_prompt(memory_budget=MemoryBudget(enabled=False))
    assert "no memory between decisions" not in disabled
    assert "Memory protocol" not in disabled


def test_system_prompt_renders_the_layout_3d_channel_with_its_flag():
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    off = build_agent_system_prompt()
    assert "layout_3d" not in off
    assert "Remembered coordinates may be stale" not in off

    on = build_agent_system_prompt(policy=PromptPolicy(
        perception=True, layout_3d=True, stable_object_ids=True))
    flat = " ".join(on.split())
    assert "- layout_3d:" in flat
    assert "whole-scene layout" in flat
    assert "cross-view spatial integration" in flat
    assert "coordinate transformation" not in flat
    assert "layout presence does not establish visibility" in flat
    # Layout entries can be omitted by annotations, identity resolution and
    # filtering as well as active_when; omission is not proof of inactivity.
    assert "absence alone does not establish a device's activation state" in flat
    assert "An omitted scene-model entry is inactive, not merely invisible" not in flat
    assert "layout_3d already describes the chamber" in flat
    assert "checkpoint_volume regions appear only with plan" in flat
    assert "Layout membership alone does not authorize entity-target actions" in flat
    # World-coordinate caveats ride any world-coordinate-receiving channel.
    assert "Remembered coordinates may be stale" in on


@pytest.mark.parametrize("grounded", [False, True])
@pytest.mark.parametrize("stable,layout,plan", [
    (False, False, False), (True, False, False), (True, True, False), (True, True, True),
])
def test_prompt_only_mentions_enabled_layout_and_plan_channels(grounded, stable, layout, plan):
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(grounded_control=grounded, policy=PromptPolicy(
        stable_object_ids=stable, layout_3d=layout, solution_plan=plan))
    assert ("layout_3d" in prompt) is layout
    assert ("solution_plan" in prompt) is plan
    assert "no current visible detection or actionable obj_frame_id" in prompt
    assert "Historical sightings do not establish current visibility" in prompt


def test_system_prompt_explains_world_geometry_and_compact_camera_to_world_pose():
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(policy=PromptPolicy(perception=True, geometry_3d=True))
    assert "Visible bbox_3d centers and half_axes, camera_pose, and player_velocity use Source world coordinates" in prompt
    assert "gravity acts along -Z" in prompt
    assert "Head/camera coordinates are x forward, y left, z up (FLU)" in prompt
    assert "camera_pose is compact T_c2w, not T_w2c" in prompt
    assert "forward, left, and up are head +X, +Y, and +Z expressed as world-space unit vectors" in prompt
    assert "All three axis vectors are supplied" in prompt
    assert "only currently visible detections" in prompt
    assert "need not calculate a projection matrix" in prompt
    flat = build_agent_system_prompt(policy=PromptPolicy(perception=True))
    assert "T_c2w" not in flat


def test_system_prompt_states_the_death_and_lifecycle_contract():
    from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt
    prompt = build_agent_system_prompt()
    assert "Run lifecycle" in prompt
    assert "ends the current life" in prompt
    assert "restored to its start-of-life state" in prompt
    assert "at the elevator exit, before pre_entrance_door" in prompt
    assert "not refunded" in prompt
    assert "never reset by a death" in prompt
    # The notebook bullet rides the memory channel: absent in the default
    # (memory-off) render, present with an enabled budget.
    assert "survives death" not in prompt
    assert "survives death" in build_agent_system_prompt(
        memory_budget=MemoryBudget())
    # Interaction contracts precede the game references; run rules precede observations.
    headings = ["# Task", "# Interaction protocol",
                "## Run rules", "### Run lifecycle", "## Observations",
                "## Decisions", "## Targeting and movement", "## Action catalog",
                "# Game mechanics", "# Spatial and motion reference", "## Action examples"]
    positions = [prompt.index(heading + "\n") for heading in headings]
    assert positions == sorted(positions)



def test_experiment_run_carries_model_memory_between_decisions(tmp_path):
    class TwoStepEnvironment(AgentEnvironment):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.clock.now += 2.0
            self.step_count += 1
            return self.executor.execute(action, remaining_seconds=remaining_seconds)

    responses = [
        {"observation": "", "reasoning": "", "actions": [{"name": "turn", "arguments": {"direction": "right", "degrees": 20}}],
         "memory": {"text": "entry checked",
                    "images": [{"life_id": 0, "env_step": 0, "note": "spawn"}]}},
        {"observation": "", "reasoning": "", "actions": [{"name": "turn", "arguments": {"direction": "left", "degrees": 10}}],
         "memory": {"text": "x" * 9999}},
    ]
    agent = NativeAgent(llm_callable=lambda **kwargs: responses.pop(0))
    runtime, clock = Runtime(), Clock()
    run = ExpRunner(runtime, make_config(tmp_path), agent=agent, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        TwoStepEnvironment(runtime, config, executor, clock))
    run.start()
    run.infer_action()
    run.execute_pending_action()

    assert not hasattr(run.current_observation, "memory")
    assert run.current_observation.image_path is None
    assert run.recorder.log_path.is_file()
    assert (run.run_dir / "rgb_images").is_dir()
    run.infer_action()
    observation = run.agent.last_model_observation
    assert observation.memory == {"text": "entry checked",
                                  "images": [{"life_id": 0, "env_step": 0, "note": "spawn"}]}
    assert observation.memory_images[0]["env_step"] == 0
    payload = observation_payload(observation)
    assert payload["memory"]["text"] == "entry checked"
    assert payload["action_feedback"]["last_actions"][0]["action"]["name"] == "turn"
    assert payload["images"][0]["env_step"] == 0 and payload["images"][-1]["env_step"] == 1

    assert len(run.agent.memory.text) == run.agent.memory_budget.max_chars
    # The truncated text update keeps the previous spawn image reference:
    # omitted notebook fields inherit, only whole-update omission freezes.
    assert [dict(item) for item in run.agent.memory.images] == [
        {"life_id": 0, "env_step": 0, "note": "spawn"}]
    records = SupervisedRunState(run, runtime).history()
    updates = [item for item in records if item["type"] == "memory_update"]
    assert [item["report"]["update"] for item in updates] == ["accepted", "accepted"]
    assert updates[1]["report"]["text_truncated_chars"] == 9999 - run.agent.memory_budget.max_chars
    summary = run.stop()
    assert summary["memory"] == {
        "enabled": True, "updates": 2, "kept_previous": 0, "truncated_updates": 1,
        "dropped_images_total": 0, "final_text_chars": run.agent.memory_budget.max_chars,
        "final_image_count": 1,
    }


def test_run_budget_section_states_numbers_and_clock_rule():
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(
        budget_seconds=300, max_model_calls=300, max_actions=5)
    assert "### Run budget" in prompt
    assert "300 seconds of game time" in prompt
    assert "at most 300 complete model returns" in prompt
    assert "failed transport attempts and incomplete streams do not consume" in prompt
    assert "at most 5 actions per decision" in prompt
    # Default clock rule: thinking is free.
    assert "paused while you reason" in prompt
    assert "charged to the play-time budget" not in prompt

    charged = build_agent_system_prompt(
        budget_seconds=60, max_model_calls=20, max_actions=5,
        count_agent_time=True)
    assert "60 seconds of game time" in charged
    assert "at most 20 complete model returns" in charged
    assert "model thinking time is charged to the play-time budget" in charged
    assert "paused while you reason" not in charged

    combined = build_agent_system_prompt(
        budget_seconds=300, max_model_calls=20, max_interactions=10)
    assert combined.count("### Run budget\n") == 1
    assert combined.count("- Play-time budget:") == 1
    assert combined.count("- Clock rule:") == 1
    assert "at most 10 action-list submissions, including rejected submissions" in combined
    assert "at most 20 complete model returns" in combined

    interactions_only = build_agent_system_prompt(max_interactions=10)
    assert "### Run budget" in interactions_only
    assert "at most 10 action-list submissions" in interactions_only
    assert "- Play-time budget:" not in interactions_only
    assert "- Model-call budget:" not in interactions_only


def test_run_budget_section_omitted_without_budgets():
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt()
    assert "### Run budget" not in prompt
    # Only one of the two budgets is not enough to render honest numbers.
    half = build_agent_system_prompt(budget_seconds=60)
    assert "### Run budget" not in half


def test_create_agent_passes_run_budget_settings_into_prompt():
    from types import SimpleNamespace

    from pbench.harnesses.pbench_baseline_harness.decision import create_agent

    agent = create_agent(SimpleNamespace(
        goal="reach the exit",
        settings={
            "model": {"name": "test-model"},
            "time_limit_seconds": 300,
            "max_model_calls": 300,
            "count_agent_time": False,
        },
    ))
    assert "300 seconds of game time" in agent.system_prompt
    assert "paused while you reason" in agent.system_prompt


@pytest.mark.parametrize("max_images", [0, 1, 3])
def test_harness_image_memory_replacement_cannot_recall_evicted_frame(max_images):
    boundary = AgentObservationBoundary(ObservationConfig(), map_id="test/map")
    updates = [
        {"text": "survives death", "images": [{"life_id": 0, "env_step": 0}]},
        {"images": [{"life_id": 1, "env_step": 1}]},
        {"images": [{"life_id": 0, "env_step": 0}]},
        None,
    ]
    harness = BaselineHarness(NativeAgent(
        memory_budget=MemoryBudget(max_images=max_images),
        llm_callable=lambda **kwargs: {
            "actions": [{"name": "wait", "arguments": {"seconds": 1}}],
            "memory": updates.pop(0),
        }))
    for step in range(4):
        obs = boundary.prepare(observation(
            life_id=0 if step == 0 else 1, env_step=step,
            image=np.full((8, 12, 3), step, dtype=np.uint8)))
        # A log path must never serve as working-memory storage.
        obs = replace(obs, image_path="missing-log-image.jpg")
        result = harness(obs)
        assert len(harness.frames) <= max_images
        assert harness.memory.text == "survives death"
        if step == 1 and max_images:
            assert harness.last_model_observation.memory_images[0]["life_id"] == 0
            assert set(harness.frames) == {(1, 1)}
        if step == 2:
            assert set(harness.frames) == ({(1, 1)} if max_images else set())
            assert result.events[0]["report"]["dropped_images"][0]["reason"] == "frame_not_available"


@pytest.mark.parametrize("invalid_images", ["bad", [{"life_id": 0, "env_step": 0, "junk": 1}]])
def test_rejected_memory_update_has_no_committed_repairs(invalid_images):
    from pbench.harnesses.pbench_baseline_harness.memory import MemoryStats
    previous = AgentMemory(text="old", images=({"life_id": 0, "env_step": 0},))
    memory, report = apply_memory_update(previous, {"text": "x" * 20, "images": invalid_images},
                                         MemoryBudget(max_chars=5), {(0, 0)})
    assert memory is previous
    assert report["text_truncated_chars"] == 0 and not report["dropped_images"]
    stats = MemoryStats()
    stats.observe(report)
    assert stats.truncated_updates == 0 and stats.dropped_images == 0


def test_invalid_selection_preserves_images_but_explicit_clear_and_partial_replace_work():
    previous = AgentMemory(text="old", images=({"life_id": 0, "env_step": 0, "note": "view"},))
    invalid = {"life_id": 0, "env_step": 999}
    memory, report = apply_memory_update(previous, {"text": "new", "images": [invalid]},
                                         MemoryBudget(), {(0, 0), (0, 1)})
    assert memory.text == "new" and memory.images == previous.images
    assert report["warnings"]
    memory, _ = apply_memory_update(previous, {"images": [invalid, {"life_id": 0, "env_step": 1}]},
                                     MemoryBudget(), {(0, 0), (0, 1)})
    assert memory.images == ({"life_id": 0, "env_step": 1},)
    for clear in ([], None):
        memory, _ = apply_memory_update(previous, {"images": clear}, MemoryBudget(), {(0, 0)})
        assert not memory.images
    memory, _ = apply_memory_update(previous, {"images": [invalid]}, MemoryBudget(max_images=0), {(0, 0)})
    assert not memory.images


@pytest.mark.parametrize("note, expected", [("omitted", "view"), (None, None), ("", None), ("new", "new")])
def test_memory_notes_and_untrusted_pose(note, expected):
    previous = AgentMemory(images=({"life_id": 0, "env_step": 0, "note": "view"},))
    item = {"life_id": 0, "env_step": 0, "camera_pose": {"fake": True}}
    if note != "omitted":
        item["note"] = note
    memory, report = apply_memory_update(previous, {"text": "new", "images": [item]}, MemoryBudget(), {(0, 0)})
    assert memory.text == "new"
    assert memory.images[0].get("note") == expected
    assert "camera_pose" not in memory.images[0]
    assert report["warnings"] and not report["errors"]


def test_harness_memory_feedback_is_delivered_once_and_pose_stays_authoritative():
    calls = []
    outputs = [
        {"text": "saved", "images": [{"life_id": 0, "env_step": 0}]},
        {"text": "updated", "images": [{"life_id": 0, "env_step": 0, "camera_pose": {"fake": True}}]},
        None, None,
    ]
    def llm(**kwargs):
        calls.append(json.loads(kwargs["user_prompt"]))
        return {"actions": [{"name": "wait", "arguments": {"seconds": 1}}], "memory": outputs.pop(0)}
    boundary = AgentObservationBoundary(ObservationConfig(perception=True, geometry_3d=True))
    harness = BaselineHarness(NativeAgent(llm_callable=llm))
    for step in range(4):
        obs = boundary.prepare(observation(env_step=step, segmentation=boxes("one"),
                                             image=np.zeros((8, 12, 3), dtype=np.uint8)))
        harness(obs)
        boundary.record_action(obs, Action("wait", {"seconds": 1}), None)
    assert "memory_update_feedback" not in calls[1]
    assert calls[2]["memory_update_feedback"]["status"] == "repaired"
    assert "memory_update_feedback" not in calls[3]
    assert "fake" not in calls[2]["images"][0]["camera_pose"]
    assert calls[2]["memory"]["text"] == "updated"
