"""One audited boundary between engine observations and baseline methods."""
from __future__ import annotations

from dataclasses import asdict, replace
import copy
import hashlib
import json
import math
import re
from pathlib import Path

from pbench.io import (to_jsonable)
from pbench.env.benchmark.observation import ObservationConfig, public_events
from pbench.control.perception.protocol import (
    PERCEPTION_EXCLUDED_SEMANTIC_CLASSES,
)
from pbench.control.perception.rendering import (
    ANNOTATION_REFERENCE_HEIGHT,
    draw_frame_label,
)


def make_object_id(map_id, targetname, entity_index, prop_class):
    """Hash a map-scoped entity identity, including its engine index."""
    identity = [str(map_id), *_entity_identity(targetname, entity_index, prop_class)]
    encoded = json.dumps(
        identity, ensure_ascii=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:8]


def _entity_identity(targetname, entity_index, prop_class):
    """Normalize identity fields consistently for hashes and cache keys."""
    name = _optional_string(targetname)
    index = _optional_entity_index(entity_index)
    classname = _optional_string(prop_class)
    if name is None and index is None:
        raise RuntimeError("an entity identity requires targetname or entity_index")
    return (name, index, classname)


def _optional_string(value):
    return value if isinstance(value, str) and value else None


def _optional_entity_index(value):
    return value if type(value) is int and value >= 0 else None


# One {alias} mention inside a map spec's plan text.
_PLAN_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def _public_vector(value, *, digits):
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)):
        raise RuntimeError("perception requires finite three-component geometry vectors")
    return [round(v, digits) for v in value]


def _public_bbox(value):
    if (not isinstance(value, dict) or not isinstance(value.get("half_axes"), (list, tuple))
            or len(value["half_axes"]) != 3):
        raise RuntimeError("perception requires a compact bbox_3d for every visible object")
    return {"center": _public_vector(value.get("center"), digits=3),
            "half_axes": [_public_vector(axis, digits=3) for axis in value["half_axes"]]}


def _public_bbox_2d(value):
    """Round the normalized 2D box; sub-pixel precision is model noise."""
    if value is None:
        return None
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or any(type(v) not in (int, float) or not math.isfinite(v)
                   or not 0.0 <= v <= 1.0 for v in value)):
        raise RuntimeError("perception requires a normalized bbox_2d for every visible object")
    return [round(float(v), 3) for v in value]


def _public_bbox_segments(value):
    if not isinstance(value, (list, tuple)):
        raise RuntimeError("3d bbox rendering requires projected segments")
    public = []
    for segment in value:
        if not isinstance(segment, (list, tuple)) or len(segment) != 2:
            raise RuntimeError("projected bbox segment must have two endpoints")
        endpoints = []
        for point in segment:
            if (not isinstance(point, (list, tuple)) or len(point) != 2
                    or any(type(v) not in (int, float) or not math.isfinite(v)
                           or not 0.0 <= v <= 1.0 for v in point)):
                raise RuntimeError("projected bbox endpoints must be normalized finite points")
            endpoints.append([round(float(v), 3) for v in point])
        public.append(endpoints)
    return public


def _public_head_pose(value):
    if not isinstance(value, dict):
        raise RuntimeError("perception requires the current head_pose")
    pose = {key: _public_vector(value.get(key), digits=3 if key == "position" else 6)
            for key in ("position", "forward", "up")}
    # Source's head axes are forward/left/up. Derive +Y from the actual
    # forward/up basis, avoiding Portal 2's misleading GetLeftVector name.
    forward, up = pose["forward"], pose["up"]
    left = [up[1] * forward[2] - up[2] * forward[1],
            up[2] * forward[0] - up[0] * forward[2],
            up[0] * forward[1] - up[1] * forward[0]]
    return {"position": pose["position"], "forward": forward,
            "left": _public_vector(left, digits=6), "up": up}


def _public_layout_entry(item):
    """Round one raw layout member; identity fields stay for boundary grounding."""
    if not isinstance(item, dict):
        raise RuntimeError("perception requires a dict per layout_3d object")
    return {
        "targetname": item.get("targetname"),
        "entity_index": item.get("entity_index"),
        "prop_class": item.get("prop_class"),
        "semantic_class": item.get("semantic_class", "unknown"),
        "bbox_3d": _public_bbox(item.get("bbox_3d")),
    }


def _public_fov(value, field):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < 180:
        raise RuntimeError(f"perception requires a valid {field}")
    return round(float(value), 6)


def _frame_key(state):
    return state["life_id"], state["env_step"]


def _resized_observation_image(image, target_size):
    """Resize one RGB observation to the model image size (width, height)."""
    import cv2

    shape = getattr(image, "shape", None)
    if shape is None or len(shape) < 2:
        raise TypeError("obs_image_size requires an array-like RGB observation")
    if (shape[1], shape[0]) == (int(target_size[0]), int(target_size[1])):
        return image
    return cv2.resize(image, (int(target_size[0]), int(target_size[1])),
                      interpolation=cv2.INTER_AREA)






def action_feedback_payload(last_actions, pose_trace=None):
    """The shared action-list response used by model inputs and durable logs."""
    if last_actions is None:
        return None
    feedback = {"last_actions": to_jsonable(last_actions)}
    if pose_trace is not None:
        feedback["pose_trace"] = to_jsonable(pose_trace)
    return feedback




RENDER_ONLY_KEYS = ("bbox_3d_segments", "bbox_label")


def _without_render_geometry(value):
    if isinstance(value, dict):
        return {key: _without_render_geometry(item) for key, item in value.items()
                if key not in RENDER_ONLY_KEYS}
    if isinstance(value, (list, tuple)):
        return [_without_render_geometry(item) for item in value]
    return value




def execution_outcome(action, result):
    """Normalize one controller result into the public execution outcome.

    ``status`` is the three-state interface flag: ``rejected`` means the
    action never started (decision, validation, budget, or a completed
    task), ``error`` means it ran and failed, ``completed`` means the
    controller finished delivering its planned inputs without claiming
    any world effect. ``detail`` carries the controller's own reason
    text, which phrases unverified effects as attempts and is prefixed
    so the rejection causes stay distinguishable.
    """
    raw = to_jsonable(result) or {}
    if raw.get("rejected") or getattr(result, "rejected", False):
        status = "rejected"
    elif raw.get("ok", raw.get("success", False)):
        status = "completed"
    else:
        status = "error"
    detail = str(raw.get("reason") or "").strip()
    if status == "error" and "completed_segments" in raw:
        segments = (getattr(action, "arguments", None) or {}).get("segments")
        if isinstance(segments, (list, tuple)) and segments:
            done = raw.get("completed_segments")
            detail = f"{detail} after {done}/{len(segments)} segments".strip()
    return {"status": status, "detail": detail}


class _ObjectTable:
    """Cache logical IDs for one map and reject truncated-hash collisions."""

    def __init__(self):
        self.map_id = None
        self.id_by_identity = {}
        self.identity_by_id = {}

    def bind(self, map_id):
        if self.map_id is not None and self.map_id != map_id:
            raise RuntimeError("an object table cannot change maps")
        self.map_id = map_id

    def obj_global_id(self, identity):
        if self.map_id is None:
            raise RuntimeError("stable object IDs require a bound map_id")
        canonical = _entity_identity(*identity)
        if canonical in self.id_by_identity:
            return self.id_by_identity[canonical]
        obj_global_id = make_object_id(self.map_id, *identity)
        previous = self.identity_by_id.get(obj_global_id)
        if previous is not None and previous != canonical:
            raise RuntimeError(f"stable object ID hash collision: {obj_global_id}")
        self.identity_by_id[obj_global_id] = canonical
        self.id_by_identity[canonical] = obj_global_id
        return obj_global_id


class AgentObservationBoundary:
    def __init__(self, config: ObservationConfig, *, map_id=None, map_spec=None):
        config.validate_agent_policy()
        self.config = config
        self.map_id = None
        self.objects = _ObjectTable()
        self.pending_batch = None
        self.current_object_ids = {}
        # The grounded plan text, latched once at bind_map: {alias} mentions
        # become {alias}(obj_global_id) with deterministic hash IDs, so the
        # string is identical on every observation.
        self._plan_text = None
        if map_id is not None:
            self.bind_map(map_id, map_spec)

    def bind_map(self, map_id, map_spec=None):
        """Bind the map namespace and ground the optional authored solution."""
        map_id = str(map_id)
        if self.map_id is not None and self.map_id != map_id:
            raise RuntimeError("an observation boundary cannot change maps")
        self.map_id = map_id
        self.objects.bind(map_id)
        if self.config.solution_plan:
            self._plan_text = self._ground_plan(map_spec)

    @staticmethod
    def _identity(targetname, entity_index, prop_class):
        return (
            _optional_string(targetname),
            _optional_entity_index(entity_index),
            _optional_string(prop_class),
        )

    def _public_layout(self, value):
        """Ground the raw whole-scene layout into public persistent-ID entries.

        Raw members arrive with engine identities and precomputed semantic
        classes; the public layout keeps only the persistent ID, the semantic
        class, and the rounded box, so no targetname, classname, or model
        leaks. Members whose identity cannot ground (neither targetname nor
        entity index) are dropped rather than published anonymous.
        """
        if (not isinstance(value, dict)
                or not isinstance(value.get("objects"), (list, tuple))):
            raise RuntimeError(
                "perception requires a layout_3d object with an objects list")
        objects = {}
        for item in value["objects"]:
            public = _public_layout_entry(item)
            if (public["semantic_class"] in PERCEPTION_EXCLUDED_SEMANTIC_CLASSES
                    or (public["semantic_class"] == "checkpoint_volume" and not self.config.solution_plan)):
                continue
            identity = self._identity(
                public["targetname"], public["entity_index"],
                public["prop_class"],
            )
            if identity[0] is None and identity[1] is None:
                continue
            obj_global_id = self.objects.obj_global_id(identity)
            if obj_global_id in objects:
                raise RuntimeError(
                    f"duplicate object identity {obj_global_id}: multiple layout entries")
            objects[obj_global_id] = {"semantic_class": public["semantic_class"],
                                      "bbox_3d": public["bbox_3d"]}
        # Camera pose has one authority in perception.proprioception.
        return {"objects": dict(sorted(objects.items()))}

    def _ground_plan(self, map_spec):
        """Ground every {alias} in the map's plan text to its persistent ID.

        The author's text stays verbatim; each placeholder only gains the
        parenthesized persistent ID, which names the same object as in the
        layout_3d channel, where the agent reads its class and box.
        """
        field = "plan_english" if self.config.solution_language == "en" else "plan"
        plan = (map_spec or {}).get(field)
        if not isinstance(plan, str) or not plan.strip():
            raise RuntimeError(
                f"map {self.map_id} declares no plan text for {field}; "
                "solution_plan: true requires one")
        items = {item.get("name"): item
                 for section in ("entities", "geometry")
                 for item in (map_spec or {}).get(section, ())}

        def ground(match):
            name = match.group(1)
            item = items.get(name)
            if item is None:
                raise RuntimeError(
                    f"plan placeholder {{{name}}} of map {self.map_id} is "
                    "not a declared entity or geometry alias")
            identity = self._identity(
                item.get("targetname"), item.get("entity_index"),
                item.get("classname"),
            )
            if identity[0] is None and identity[1] is None:
                raise RuntimeError(
                    f"plan placeholder {{{name}}} of map {self.map_id} has "
                    "no resolvable entity identity")
            return f"{{{name}}}({self.objects.obj_global_id(identity)})"

        return _PLAN_PLACEHOLDER.sub(ground, plan)

    def _pending_frame_ref(self, obs):
        """Start or continue the pending round for this decision's frame."""
        if obs.policy is None:
            raise RuntimeError("recording requires a prepared public observation")
        if (self.pending_batch is not None
                and self.pending_batch["state_ref"] != obs.frame_ref):
            raise RuntimeError("observe the resulting state before recording another action")
        if self.pending_batch is None:
            self.pending_batch = {"state_ref": obs.frame_ref, "records": []}
        return self.pending_batch

    def record_action(self, obs, action, outcome):
        """Append one executed action to the pending round's records."""
        pending = self._pending_frame_ref(obs)
        record = {"action": to_jsonable(action)}
        if outcome is not None and self.config.execution_feedback:
            record["execution"] = copy.deepcopy(outcome)
        pending["records"].append(record)

    def record_skipped_actions(self, obs, actions, detail):
        """Complete the round with trailing actions that never ran."""
        pending = self._pending_frame_ref(obs)
        for action in actions:
            record = {"action": to_jsonable(action)}
            if self.config.execution_feedback:
                record["execution"] = {"status": "skipped", "detail": detail}
            pending["records"].append(record)

    def record_pose_trace(self, obs, samples):
        """Stage the shared trace once, alongside this round's action records."""
        if self.config.execution_feedback and self.config.perception and self.config.geometry_3d:
            self._pending_frame_ref(obs)["pose_trace"] = copy.deepcopy(tuple(samples))

    def pending_action_feedback(self):
        """Return the complete action response, including any unexecuted tail."""
        if self.pending_batch is None:
            return None
        return action_feedback_payload(self.pending_batch["records"],
                                       self.pending_batch.get("pose_trace"))

    def record_decision_error(self, obs, error):
        """Stage a rejected decision (no parseable action) as the round."""
        if not self.config.execution_feedback:
            return
        pending = self._pending_frame_ref(obs)
        pending["records"].append({
            "action": None,
            "execution": {"status": "rejected",
                                 "detail": f"invalid decision: {error}"},
        })

    def _complete_last_actions(self, obs):
        """Close the staged round into the public last_actions list."""
        pending = self.pending_batch
        if pending is None:
            return None
        if obs.env_step != pending["state_ref"]["env_step"] + 1:
            raise RuntimeError("the observed state must follow exactly one execution round")
        self.pending_batch = None
        return tuple(copy.deepcopy(record) for record in pending["records"])




    def prepare(self, obs):
        config = self.config
        self.current_object_ids = {}
        if config.obs_image_size is not None:
            # Resize once at the boundary: the on-disk rgb_images archive,
            # notebook frame references, and every model-facing payload all
            # share the configured resolution.
            obs = replace(obs, image=_resized_observation_image(
                obs.image, config.obs_image_size))
        segmentation = None
        head_pose = None
        if config.perception:
            raw = obs.segmentation
            if raw is None:
                raise RuntimeError("perception enabled but unavailable")
            head_pose = (
                _public_head_pose(raw.get("head_pose"))
                if config.geometry_3d else None
            )
            horizontal_fov = _public_fov(
                raw.get("horizontal_fov_degrees"), "horizontal_fov_degrees",
            )
            vertical_fov = _public_fov(
                raw.get("vertical_fov_degrees"), "vertical_fov_degrees",
            )
            objects = []
            for item in raw.get("objects", ()):
                info = item.get("entity_info", {})
                if (info.get("semantic_class") in PERCEPTION_EXCLUDED_SEMANTIC_CLASSES
                        or (info.get("semantic_class") == "checkpoint_volume" and not config.solution_plan)):
                    continue
                public = {"obj_frame_id": item["bbox_label"],
                          "semantic_class": info.get("semantic_class", "unknown"),
                          "bbox_2d": _public_bbox_2d(item.get("bbox_2d"))}
                if config.geometry_3d:
                    public["bbox_3d"] = _public_bbox(item.get("bbox_3d"))
                    if config.bbox_render_mode == "3d":
                        public["bbox_3d_segments"] = _public_bbox_segments(item.get("segments"))
                identity = self._identity(
                        info.get("targetname"), info.get("entity_index"),
                        info.get("prop_class"),
                    )
                if config.stable_object_ids:
                    public["obj_global_id"] = self.objects.obj_global_id(identity)
                    if public["obj_global_id"] in self.current_object_ids:
                        raise RuntimeError(
                            f"duplicate object identity {public['obj_global_id']}: multiple visible entries")
                    self.current_object_ids[public["obj_global_id"]] = item["bbox_label"]
                objects.append(public)
            segmentation = {"image_size": raw["image_size"],
                            "head_pose": head_pose,
                            "horizontal_fov_degrees": horizontal_fov,
                            "vertical_fov_degrees": vertical_fov,
                            "annotation_type": "engine_object_boxes", "objects": objects}
            if config.geometry_3d:
                segmentation["coordinate_frame"] = "source_world_z_up"
                if raw.get("player_velocity") is None:
                    raise RuntimeError("perception requires player_velocity; update the installed benchmark VScript")
                segmentation["player_velocity"] = _public_vector(
                    raw["player_velocity"], digits=3)
            if config.layout_3d:
                segmentation["layout_3d"] = self._public_layout(
                    raw.get("layout_3d"))
        # VScript retains its curated output and duplicate-suppression policy.
        # All tracks receive the same global event delta, with no instance
        # binding even when perception/Layout/plan expose stable object IDs.
        # Do not merge by anonymous content: distinct objects may emit equal
        # events. Keep source order and timestamps; engine seen telemetry is
        # private, just like predicates, progress and relation payloads.
        events = (
            tuple(event for event in public_events(obs.new_events)
                  if event["event_type"] != "seen")
            if config.event_feedback else ()
        )
        policy = asdict(config)
        policy.update(console=False, predicates=False, progress=False, seen=False)
        prepared = replace(obs,
                       console_delta="", predicate_history=(), progress_history=(), seen_objects=(),
                       new_events=events, segmentation=segmentation,
                       solution_plan=self._plan_text, policy=policy)
        pose_trace = (self.pending_batch or {}).get("pose_trace")
        last_actions = self._complete_last_actions(prepared)
        prepared = replace(prepared, last_actions=last_actions, pose_trace=pose_trace)
        return prepared


def observation_payload(obs):
    """Environment-owned public state; contains no agent memory or messages."""
    policy = obs.policy or {}
    stable = {}
    if policy.get("solution_plan") and obs.solution_plan:
        stable["solution_plan"] = obs.solution_plan
    if policy.get("layout_3d") and obs.layout_3d is not None:
        stable["layout_3d"] = to_jsonable(obs.layout_3d)
    feedback = action_feedback_payload(obs.last_actions, obs.pose_trace)
    if feedback is not None:
        stable["action_feedback"] = feedback
    if policy.get("perception", obs.perception is not None):
        stable["perception"] = to_jsonable(obs.perception)
    if policy.get("event_feedback", policy.get("events", bool(obs.new_events))):
        stable["event_feedback"] = to_jsonable(obs.new_events)
    return {**stable, "life_id": obs.life_id, "env_step": obs.env_step,
            "game_time_seconds": obs.game_time_seconds,
            "remaining_seconds": obs.remaining_seconds,
            "remaining_interactions": obs.remaining_interactions,
            "images": [{**obs.frame_ref, "game_time_seconds": obs.game_time_seconds}]}
