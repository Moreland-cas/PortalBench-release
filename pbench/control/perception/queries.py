"""Perception queries and snapshot state for one running game."""

from __future__ import annotations

import copy
import json
import logging
import math
import time
import uuid
from typing import Any, Callable, Sequence
from pbench.control.common.types import EntityRef, InstanceRef, ProjectedInstance, InstanceVisibilityMode
from pbench.control.common.geometry import (
    as_image_size, as_projected_segments,
)
from .projection import Camera, compact_world_bbox, world_corners
from .rendering import bbox_color_rgb
from .protocol import (
    _INSTANCE_BBOX_CLASSNAMES,
    _INSTANCE_BBOX_CLASSNAME_SET,
    _DEFAULT_INSTANCE_BBOX_CLASS_BATCH_SIZE,
    _INSTANCE_VISIBILITY_MODES,
    select_instance_bbox_classnames,
    extract_instance_bbox_batch,
    semantic_class_for,
    PERCEPTION_MAX_DISTANCE,
    SegmentationQuerySuspended,
)


_LOGGER = logging.getLogger(__name__)
_SUSPENSION_RECOVERY_LIMIT = 4
_SUSPENSION_RECOVERY_SECONDS = 5.0


# Puzzle-maker barriers compile to several trigger brushes sharing one
# instance-prefixed targetname; Source targetnames are I/O groups, not unique
# ids. The payload exposes the logical barrier as one box, like the glass
# pane merge on the VScript side.
_MERGED_HAZARD_CLASSNAMES = frozenset({"trigger_portal_cleanser", "trigger_hurt"})


def _union_axis_aligned_corners(corners: Sequence[Sequence[float]]) -> tuple:
    """Eight wire-ordered corners of the AABB hull of the given points.

    Matches the entity OBB corner order used across the wire and projection
    (product(x, y, z) with z fastest, like itertools.product).
    """
    lows = [min(point[axis] for point in corners) for axis in range(3)]
    highs = [max(point[axis] for point in corners) for axis in range(3)]
    return tuple(
        (x, y, z)
        for x in (lows[0], highs[0])
        for y in (lows[1], highs[1])
        for z in (lows[2], highs[2])
    )


def _merge_same_name_hazard_groups(
    entities: dict[int, tuple],
    identities: dict[int, str],
) -> dict[int, tuple]:
    """Collapse same-targetname hazard brushes onto their smallest-index member.

    Mutates ``entities``/``identities`` in place and returns
    ``{anchor index: merged corners}`` for every group that actually merged.
    """
    groups: dict[tuple[str, str], list[int]] = {}
    for index, entry in entities.items():
        classname, name, synthetic = entry[0], entry[1], entry[3]
        if synthetic or classname not in _MERGED_HAZARD_CLASSNAMES or not name:
            continue
        groups.setdefault((classname, name), []).append(index)
    merged: dict[int, tuple] = {}
    for indexes in groups.values():
        if len(indexes) < 2:
            continue
        points = [corner for index in indexes if entities[index][2]
                  for corner in entities[index][2]]
        if not points:
            continue
        anchor = min(indexes)
        merged_corners = _union_axis_aligned_corners(points)
        entry = entities[anchor]
        entities[anchor] = (entry[0], entry[1], merged_corners, *entry[3:])
        for index in indexes:
            if index == anchor:
                continue
            entities.pop(index, None)
            identities.pop(index, None)
        merged[anchor] = merged_corners
    return merged


def _trace_visible_entities(query, token, candidates, batch_size) -> set[int]:
    visible = set()
    # Bound console input as well as VM work (Source truncates long commands).
    trace_batches = []
    pending = []
    for candidate in candidates:
        proposed = pending + [candidate]
        if pending and (len(proposed) > min(batch_size, 16)
                        or len(json.dumps(proposed, separators=(",", ":"))) > 400):
            trace_batches.append(pending)
            pending = []
        pending.append(candidate)
    if pending:
        trace_batches.append(pending)
    for trace_batch in trace_batches:
        requests = dict(trace_batch)
        items = query("Trace", token, list(requests.items()))
        received = set()
        for item in items:
            index, mask = item.get("entity_index"), item.get("visible_mask")
            if (type(index) is not int or index not in requests or index in received
                    or type(mask) is not int or mask < 0
                    or mask & ~((1 << len(requests[index])) - 1)):
                raise RuntimeError("invalid segmentation raytrace response")
            received.add(index)
            if mask:
                visible.add(index)
        if received != set(requests):
            raise RuntimeError("incomplete segmentation raytrace batch")
    return visible


def _project_visible_entities(camera, entities, visible) -> list[ProjectedInstance]:
    projections = []
    for index, (classname, name, corners, synthetic, model,
                portal_pair_active, _gate_hidden) in entities.items():
        if index in visible:
            segments = camera.project_box(corners)
            projections.append(ProjectedInstance(
                instance_id=index, entity_index=None if synthetic else index, classname=classname,
                targetname=name, segments=segments,
                bbox_2d=camera.project_bounds(corners), model=model,
                portal_pair_active=portal_pair_active,
            ))
    return projections


def _add_scene_annotations(result, entities, identities, *, include_layout) -> None:
    result["_identity_registry"] = [
        {
            "targetname": name or None,
            "entity_index": None if synthetic else index,
            "prop_class": classname,
            "model": model,
            "portal_pair_active": portal_pair_active,
            "semantic_class": semantic_class_for(
                classname, name, model,
                portal_pair_active=portal_pair_active,
            ),
            **({"_identity": identities[index]} if index in identities else {}),
        }
        for index, (classname, name, _corners, synthetic, model,
                    portal_pair_active, gate_hidden) in entities.items()
        if not gate_hidden
    ]
    if include_layout:
        # The whole-scene layout mirrors the identity registry plus one
        # compact world box per member, with two exceptions to the
        # snapshot's own membership rules: visibility never filters it
        # (the trace above feeds only the projected objects), and
        # seen-gate-hidden members -- absent from objects and the
        # registry until the chamber is entered -- are included, so only
        # spec active_when gating (applied before the snapshot exists)
        # can keep an instance out. Empty-corner members (dormant
        # entities) carry no geometry and are skipped.
        result["layout_3d"] = {
            "head_pose": dict(result["head_pose"]),
            "objects": sorted(
                (
                    {
                        "targetname": name or None,
                        "entity_index": None if synthetic else index,
                        "prop_class": classname,
                        "model": model,
                        "portal_pair_active": portal_pair_active,
                        "semantic_class": semantic_class_for(
                            classname, name, model,
                            portal_pair_active=portal_pair_active,
                        ),
                        "bbox_3d": compact_world_bbox(corners),
                    }
                    for index, (classname, name, corners, synthetic, model,
                                portal_pair_active, _gate_hidden) in entities.items()
                    if corners
                ),
                key=lambda item: (item["prop_class"],
                                  item["targetname"] or "",
                                  item["entity_index"] if item["entity_index"] is not None else -1),
            ),
        }


def _read_snapshot_geometry(query, token, header, cache, known_revision, camera, *,
                            scene, allowed_classnames, batch_size, max_distance,
                            visibility_mode, metrics):
    """Build a candidate snapshot without mutating the published geometry cache."""
    revision = known_revision
    old_assets = cache.get("assets", {})
    new_assets = {}
    entities = {}
    identities = {}
    candidates = []
    metrics["candidate_count"] = header["count"]
    for start in range(0, header["count"], batch_size):
        count = min(batch_size, header["count"] - start)
        items = query("Read", token, start, count, known_revision)
        if len(items) != count:
            raise RuntimeError("incomplete segmentation geometry batch")
        for offset, item in enumerate(items):
            try:
                index, classname, name = item["entity_index"], item["classname"], item["targetname"]
                synthetic = item.get("synthetic", False)
                gate_hidden = item.get("gate_hidden", False)
                policy, version = item["policy"], item["revision"]
                model = None if synthetic else item.get("model")
                # prop_portal carries the live link state for the
                # active/inactive semantic split; absence keeps the base
                # portal class (stale vscripts or unrelated channels).
                portal_pair_active = (
                    item.get("portal_pair_active")
                    if classname == "prop_portal" and not synthetic
                    else None
                )
                if type(portal_pair_active) is not bool:
                    portal_pair_active = None
                if (classname == "prop_portal" and not synthetic
                        and item.get("portal_ghost") is True):
                    # Engine-invalidated portal remnant: the engine no
                    # longer renders it (no decal on the wall), so
                    # reporting it would contradict the image the model
                    # is looking at -- active/inactive portals both have
                    # a visible decal, a ghost has none. Drop it from
                    # every agent-facing channel (semantic snapshot and
                    # scene model/layout alike); the disappearance is
                    # disclosed as a portal OnDisappeared event instead.
                    metrics["portal_ghost_dropped"] = (
                        metrics.get("portal_ghost_dropped", 0) + 1)
                    continue
                if (type(index) is not int or index < 0 or index in entities
                        or classname not in allowed_classnames or not isinstance(name, str)
                        or type(synthetic) is not bool
                        or type(gate_hidden) is not bool
                        or (not synthetic and not isinstance(model, str))
                        or (synthetic and (classname not in ("pbench_plane", "pbench_volume", "barrier")
                                           or not scene))
                        or policy not in ("static", "moving", "volatile")
                        or type(version) is not int or version < 0
                        or (scene and version == 0)):
                    raise ValueError(
                        "invalid entity identity"
                        if synthetic or isinstance(model, str)
                        else "missing entity model; update pbench vscripts and re-run init_pbench")
                key = (index, classname, name, version)
                if "corners" not in item and scene and policy == "static" and key not in old_assets:
                    # A gate or another client can reveal assets older than our watermark.
                    fetched = query("Read", token, start + offset, 1, 0)
                    if (len(fetched) != 1 or "corners" not in fetched[0]
                            or {k: v for k, v in fetched[0].items() if k != "corners"} != item):
                        raise ValueError("geometry identity changed during cache refill")
                    item = fetched[0]
                if "corners" in item:
                    metrics["geometry_updates"] += 1
                    corners = () if item["corners"] == [] else world_corners(item["corners"])
                else:
                    if not scene or policy != "static":
                        raise ValueError("missing live geometry")
                    corners = old_assets[key]
                    metrics["static_cache_hits"] += 1
                if scene and policy == "static":
                    new_assets[key] = corners
                revision = max(revision, version)
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError("invalid segmentation geometry or stale cache") from exc
            entities[index] = (
                classname, name, corners, synthetic, model,
                portal_pair_active, gate_hidden,
            )
            if isinstance(item.get("instance_uid"), str) and item["instance_uid"]:
                identities[index] = item["instance_uid"]
            # Seen-gate-hidden members are layout-only: they never enter
            # the visibility pipeline, so objects, traces, and the
            # identity registry keep their pre-entry collapse exactly as
            # if the snapshot had been cleared to the entrance door.
            if corners and not gate_hidden:
                samples = camera.visibility_samples(corners, max_distance, visibility_mode)
                if samples:
                    candidates.append((index, [tuple(round(v, 4) for v in point) for point in samples]))
    merged_corners_by_anchor = _merge_same_name_hazard_groups(entities, identities)
    if merged_corners_by_anchor:
        # The union box replaces its members' visibility candidacy, so one
        # trace covers the whole logical barrier.
        alive = set(entities)
        candidates = [(index, points) for index, points in candidates if index in alive]
        metrics["merged_hazard_groups"] = len(merged_corners_by_anchor)
        for anchor, merged_corners in merged_corners_by_anchor.items():
            candidates = [(index, points) for index, points in candidates
                          if index != anchor]
            samples = camera.visibility_samples(merged_corners, max_distance, visibility_mode)
            if samples:
                candidates.append(
                    (anchor, [tuple(round(v, 4) for v in point) for point in samples]))
    return entities, identities, candidates, new_assets, revision


class InstanceQueries:
    def __init__(self, command: Callable[..., str], wait_for_player_view_ready: Callable[[], None]):
        self._command = command
        self._wait_for_player_view_ready = wait_for_player_view_ready
        self._latest_segmentation: dict[str, Any] | None = None
        self._scene_geometry_cache: dict[tuple[str, ...], dict[str, Any]] = {}
        self._last_segmentation_metrics: dict[str, Any] = {}
        self._snapshot_sequence = 0
        self._object_ids: dict[str, int] = {}
        self._object_ids_snapshot: str | None = None
        self._visible_frame_ids: frozenset[int] | None = None
        self._frame_ids_snapshot: str | None = None

    @property
    def latest_snapshot(self) -> dict[str, Any] | None:
        """Return a detached copy so consumers cannot alter frame resolution."""
        return copy.deepcopy(self._latest_segmentation)

    @property
    def metrics(self) -> dict[str, Any]:
        return dict(self._last_segmentation_metrics)

    def bind_visible_frame_ids(self, snapshot_id: str, frame_ids: list[int]) -> None:
        """Limit action selectors to objects delivered in this observation."""
        snapshot = self._latest_segmentation
        if snapshot is None or snapshot.get("snapshot_id") != snapshot_id:
            raise ValueError("frame IDs must bind to the current segmentation snapshot")
        labels = {item["bbox_label"] for item in snapshot["objects"]}
        if any(type(label) is not int or label not in labels for label in frame_ids):
            raise ValueError("frame IDs must identify current-frame visible objects")
        self._visible_frame_ids = frozenset(frame_ids)
        self._frame_ids_snapshot = snapshot_id

    def resolve_frame_id(self, obj_frame_id: int) -> EntityRef:
        """Resolve a public frame label; direct Python callers use raw labels."""
        if type(obj_frame_id) is not int or obj_frame_id <= 0:
            raise ValueError("obj_frame_id must be a positive integer")
        if self._visible_frame_ids is not None:
            snapshot = self._latest_segmentation
            if snapshot is None or snapshot.get("snapshot_id") != self._frame_ids_snapshot:
                raise ValueError("obj_frame_id requires a current-frame visible-ID binding")
            if obj_frame_id not in self._visible_frame_ids:
                raise ValueError("obj_frame_id is not visible in the decision frame")
        return self.resolve_bbox_label(obj_frame_id, parameter_name="obj_frame_id")

    def bind_visible_object_ids(self, snapshot_id: str, object_ids: dict[str, int]) -> None:
        """Bind only publicly visible IDs to the matching complete snapshot.

        Layout and historical sightings must never populate this mapping.
        A subsequent capture invalidates the binding until explicitly rebound.
        """
        snapshot = self._latest_segmentation
        if (not isinstance(snapshot_id, str) or not snapshot_id
                or snapshot is None or snapshot.get("snapshot_id") != snapshot_id):
            raise ValueError("object IDs must bind to the current segmentation snapshot")
        labels = {item["bbox_label"] for item in snapshot["objects"]}
        if (any(not isinstance(key, str) or not key for key in object_ids)
                or any(type(label) is not int or label not in labels
                       for label in object_ids.values())
                or len(set(object_ids.values())) != len(object_ids)):
            raise ValueError("object IDs must identify distinct current-frame visible objects")
        self._object_ids = dict(object_ids)
        self._object_ids_snapshot = snapshot_id

    def resolve_object_id(self, obj_global_id: str) -> EntityRef:
        """Resolve a stable ID only when it was disclosed in this exact frame."""
        if not isinstance(obj_global_id, str) or not obj_global_id:
            raise ValueError("obj_global_id must be a non-empty string")
        snapshot = self._latest_segmentation
        if (snapshot is None
                or snapshot.get("snapshot_id") != self._object_ids_snapshot):
            raise ValueError("obj_global_id requires a current-frame visible-ID binding")
        if obj_global_id not in self._object_ids:
            raise ValueError(f"obj_global_id {obj_global_id!r} is not visible in the decision frame")
        return self.resolve_bbox_label(self._object_ids[obj_global_id],
                                       parameter_name="obj_global_id")

    def resolve_bbox_label(
        self,
        bbox_label: int,
        *,
        expected_prop_classes: Sequence[str] | None = None,
        parameter_name: str = "bbox_label",
    ) -> EntityRef:
        """Resolve one object from the latest complete segmentation snapshot."""
        if (
            isinstance(bbox_label, bool)
            or not isinstance(bbox_label, int)
            or bbox_label <= 0
        ):
            raise ValueError(f"{parameter_name} must be a positive integer")
        snapshot = self._latest_segmentation
        if snapshot is None:
            raise ValueError(
                f"{parameter_name} requires a successful get_perception or "
                "get_scene_perception call first"
            )
        selected = next(
            (
                item
                for item in snapshot["objects"]
                if item.get("bbox_label") == bbox_label
            ),
            None,
        )
        if selected is None:
            raise ValueError(
                f"{parameter_name} {bbox_label} is not present in the "
                "latest segmentation"
            )
        info = selected["entity_info"]
        prop_class = info["prop_class"]
        if expected_prop_classes is not None and prop_class not in set(
            expected_prop_classes
        ):
            raise ValueError(
                f"{parameter_name} {bbox_label} has prop_class "
                f"{prop_class!r}; expected one of {sorted(set(expected_prop_classes))!r}"
            )
        return EntityRef(
            targetname=None if info["entity_index"] is not None else info["targetname"],
            entity_index=info["entity_index"],
        )

    def find_visible_instance_entities(
        self,
        image_size: Sequence[int],
        *,
        max_distance: float = PERCEPTION_MAX_DISTANCE,
        classnames: Sequence[str] | None = None,
        visibility_mode: InstanceVisibilityMode = "all_corners",
    ) -> tuple[InstanceRef, ...]:
        """Return supported entities with at least one visible OBB corner.

        With ``classnames=None`` (the default), every supported device
        classname except ``player`` is considered, including portals. Pass a
        tuple/list such as ``("prop_floor_button",)`` to query only those
        supported classes; pass ``("player",)`` to request the player
        explicitly. An entity is emitted when at least one of its eight
        oriented bbox corners has a direct, non-occluded ray from the player
        eye. Corners outside the camera frustum are not ray-traced. For
        ``classnames=None``, the default classes are queried in small,
        independent VScript batches and their results are merged; this prevents
        dense maps from exhausting Source's single-script execution budget. An
        explicit ``classnames`` sequence is sent as one batch. The result only
        contains identity; call :meth:`project_instance_bbox` for geometry.
        ``visibility_mode="nearest_corner"`` checks only the bbox corner
        nearest to the player eye after the same frustum/raytrace tests.
        """
        width, height = as_image_size(image_size)
        if not math.isfinite(max_distance) or max_distance <= 0.0:
            raise ValueError("max_distance must be a finite positive number")
        if (
            not isinstance(visibility_mode, str)
            or visibility_mode not in _INSTANCE_VISIBILITY_MODES
        ):
            raise ValueError(
                "visibility_mode must be 'all_corners' or 'nearest_corner'"
            )
        visibility_mode_index = _INSTANCE_VISIBILITY_MODES[visibility_mode]
        selected_classnames = select_instance_bbox_classnames(classnames)
        if not selected_classnames:
            return ()

        self._wait_for_player_view_ready()
        instances: list[InstanceRef] = []
        seen_entindices: set[int] = set()
        aspect_ratio = width / height
        if classnames is None:
            classname_batches = tuple(
                selected_classnames[index : index + _DEFAULT_INSTANCE_BBOX_CLASS_BATCH_SIZE]
                for index in range(
                    0,
                    len(selected_classnames),
                    _DEFAULT_INSTANCE_BBOX_CLASS_BATCH_SIZE,
                )
            )
        else:
            classname_batches = (selected_classnames,)

        payloads: list[dict[str, Any]] = []
        for classname_batch in classname_batches:
            vscript_classnames = json.dumps(
                classname_batch,
                separators=(",", ":"),
            )
            output = self._command(
                "script PBench.ApiControl.PrintVisibleDeviceEntities("
                f"{vscript_classnames},{max_distance:.17g},{aspect_ratio:.17g},"
                f"{visibility_mode_index})",
                timeout=5.0,
            )
            payloads.extend(extract_instance_bbox_batch(output))

        for payload in payloads:
            try:
                instance_id = int(payload["entity_index"])
                entity_index = instance_id
                targetname = str(payload["targetname"])
                classname = str(payload["classname"])
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError(
                    f"instance bbox response is malformed: {payload!r}"
                ) from exc

            if instance_id in seen_entindices:
                raise RuntimeError(
                    "instance bbox response contains a duplicate "
                    f"instance_id {instance_id}"
                )

            seen_entindices.add(instance_id)
            instances.append(InstanceRef(entity_index, classname, targetname))

        return tuple(instances)


    def _get_observation_segmentation(
        self, image_size, *, scene, max_distance, classnames, visibility_mode, batch_size,
        include_volumes=False, include_layout=False,
    ):
        width, height = as_image_size(image_size)
        if not math.isfinite(max_distance) or max_distance <= 0:
            raise ValueError("max_distance must be finite and positive")
        if not isinstance(visibility_mode, str) or visibility_mode not in _INSTANCE_VISIBILITY_MODES:
            raise ValueError("invalid visibility_mode")
        if type(batch_size) is not int or batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        if type(include_volumes) is not bool:
            raise ValueError("include_volumes must be a boolean")
        if include_volumes and not scene:
            raise ValueError("volume annotation requires scene perception")
        if type(include_layout) is not bool:
            raise ValueError("include_layout must be a boolean")
        if include_layout and not scene:
            raise ValueError("layout annotation requires scene perception")
        selected = select_instance_bbox_classnames(classnames)
        if classnames is not None and "pbench_volume" in selected:
            raise ValueError("segmentation does not support custom volume geometry")
        selected = tuple(sorted(set(selected) - {"pbench_volume"}))
        # Requested milestone regions arrive as synthetic items outside the
        # classname wire protocol; without the request they are not public.
        allowed_classnames = set(selected) | {"pbench_volume"} if include_volumes else set(selected)
        started = time.perf_counter()
        metrics = {"command_count": 0, "response_bytes": 0, "request_bytes": 0,
                   "candidate_count": 0, "trace_entity_count": 0, "trace_corner_count": 0,
                   "geometry_updates": 0, "static_cache_hits": 0,
                   "suspension_recoveries": 0}
        self._last_segmentation_metrics = {}
        self._wait_for_player_view_ready()
        ready_at = time.perf_counter()
        recovery_deadline = None
        last_suspension = None

        def query(method, *args):
            nonlocal recovery_deadline, last_suspension
            timeout = 5.0
            if recovery_deadline is not None:
                timeout = min(timeout, recovery_deadline - time.monotonic())
                if timeout <= 0:
                    raise SegmentationQuerySuspended(
                        "segmentation suspension recovery deadline exhausted"
                    ) from last_suspension
            command = "script PBench.Segmentation." + method + "(" + ",".join(
                json.dumps(arg, separators=(",", ":"), allow_nan=False) for arg in args
            ) + ")"
            metrics["command_count"] += 1
            metrics["request_bytes"] += len(command.encode("utf-8"))
            output = self._command(command, timeout=timeout)
            metrics["response_bytes"] += len(output.encode("utf-8"))
            if recovery_deadline is not None and time.monotonic() >= recovery_deadline:
                raise SegmentationQuerySuspended(
                    "segmentation suspension recovery deadline exhausted"
                ) from last_suspension
            try:
                return extract_instance_bbox_batch(output)
            except SegmentationQuerySuspended as exc:
                # Only these reads are safe to replay on the same snapshot.
                # Begin replaces engine state; Finish destroys it.
                if method not in {"Read", "Trace"}:
                    raise
                last_suspension = exc
                if recovery_deadline is None:
                    recovery_deadline = time.monotonic() + _SUSPENSION_RECOVERY_SECONDS
                if metrics["suspension_recoveries"] >= _SUSPENSION_RECOVERY_LIMIT:
                    raise SegmentationQuerySuspended(
                        "segmentation suspension recovery retry limit exhausted"
                    ) from exc
                metrics["suspension_recoveries"] += 1
                _LOGGER.warning("Segmentation %s suspended; recovering on the same "
                                "snapshot (%s/%s)", method,
                                metrics["suspension_recoveries"], _SUSPENSION_RECOVERY_LIMIT)
                # Discard every item from the interrupted response. Publish
                # only after both halves and Finish validate successfully.
                if method == "Read":
                    token, start, count, known = args
                    if count > 1:
                        half = count // 2
                        return (query(method, token, start, half, known)
                                + query(method, token, start + half, count - half, known))
                else:
                    token, requests = args
                    if len(requests) > 1:
                        half = len(requests) // 2
                        return (query(method, token, requests[:half])
                                + query(method, token, requests[half:]))
                return query(method, *args)

        token = uuid.uuid4().hex
        # The fifth Begin argument rides only the layout request: stale
        # vscripts with the four-argument Begin keep serving every default
        # and volume call, and only an explicit layout run demands the
        # updated scripts.
        begin_args = [scene, [_INSTANCE_BBOX_CLASSNAMES.index(name) for name in selected],
                      token, include_volumes]
        if include_layout:
            begin_args.append(True)
        header = query("Begin", *begin_args)
        try:
            if len(header) != 1:
                raise ValueError("expected one snapshot header")
            header = header[0]
            if (header["snapshot_id"] != token or type(header["count"]) is not int
                    or not 0 <= header["count"] <= 100000
                    or type(header["generation"]) is not int
                    or header["generation"] < (1 if scene else 0)
                    or not isinstance(header["epoch"], str) or not header["epoch"]):
                raise ValueError("invalid snapshot identity")
            game_time = float(header["time"])
            if not math.isfinite(game_time):
                raise ValueError("invalid snapshot time")
            camera = Camera.from_payload(header, width / height)
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("invalid segmentation snapshot header") from exc

        cache = self._scene_geometry_cache.get(selected, {}) if scene else {}
        identity = (header["epoch"], header["generation"])
        if cache.get("identity") != identity or game_time < cache.get("time", -1):
            cache = {}
        known_revision = cache.get("revision", 0)
        geometry_at = time.perf_counter()
        entities, identities, candidates, new_assets, revision = _read_snapshot_geometry(
            query, token, header, cache, known_revision, camera,
            scene=scene, allowed_classnames=allowed_classnames, batch_size=batch_size,
            max_distance=max_distance, visibility_mode=visibility_mode, metrics=metrics,
        )
        read_at = time.perf_counter()
        metrics["trace_entity_count"] = len(candidates)
        metrics["trace_sample_count"] = sum(len(points) for _, points in candidates)
        metrics["trace_corner_count"] = metrics["trace_sample_count"]
        visible = _trace_visible_entities(query, token, candidates, batch_size)
        trace_at = time.perf_counter()
        # Validate even an empty/out-of-frustum result before publishing it.
        if query("Finish", token):
            raise RuntimeError("unexpected segmentation finish payload")
        finish_at = time.perf_counter()
        projections = _project_visible_entities(camera, entities, visible)
        if scene:
            # Commit only complete snapshots; failed batches cannot poison the cache.
            self._scene_geometry_cache[selected] = {
                "identity": identity, "revision": revision, "assets": new_assets, "time": game_time,
            }
            if len(self._scene_geometry_cache) > 8:
                del self._scene_geometry_cache[next(iter(self._scene_geometry_cache))]
        finished = time.perf_counter()
        metrics.update(
            ready_ms=(ready_at - started) * 1000,
            begin_ms=(geometry_at - ready_at) * 1000,
            geometry_filter_ms=(read_at - geometry_at) * 1000,
            trace_ms=(trace_at - read_at) * 1000,
            finish_projection_ms=(finished - finish_at) * 1000,
            total_ms=(finished - started) * 1000,
        )
        self._last_segmentation_metrics = metrics
        result = self._segmentation_snapshot((width, height), projections)
        result["head_pose"] = {
            "position": [round(value, 3) for value in camera.eye],
            "forward": [round(value, 6) for value in camera.forward],
            "up": [round(value, 6) for value in camera.up],
        }
        # Captured with the camera snapshot while the game is paused. Keep
        # world coordinates for both the private sidecar and public boundary;
        # visible boxes and body velocity share this world frame.
        result["player_velocity"] = header.get("player_velocity")
        result["horizontal_fov_degrees"] = round(camera.horizontal_fov_degrees, 6)
        result["vertical_fov_degrees"] = round(camera.vertical_fov_degrees, 6)
        for item, instance in zip(result["objects"], projections):
            item["bbox_3d"] = compact_world_bbox(entities[instance.instance_id][2])
            if instance.instance_id in identities:
                item["_identity"] = identities[instance.instance_id]
        _add_scene_annotations(result, entities, identities, include_layout=include_layout)
        self._latest_segmentation = copy.deepcopy(result)
        return result


    def _segmentation_snapshot(
        self,
        image_size: tuple[int, int],
        projections: Sequence[ProjectedInstance],
    ) -> dict[str, Any]:
        width, height = image_size
        objects = []
        for index, instance in enumerate(projections, start=1):
            objects.append({
                "bbox_label": index,
                "bbox_color_rgb": list(bbox_color_rgb(index)),
                "entity_info": {
                    "targetname": instance.targetname or None,
                    "entity_index": instance.entity_index,
                    "prop_class": instance.classname,
                    "model": instance.model,
                    "semantic_class": semantic_class_for(
                        instance.classname,
                        instance.targetname,
                        instance.model,
                        portal_pair_active=instance.portal_pair_active,
                    ),
                },
                "segments": [
                    [list(point_a), list(point_b)]
                    for point_a, point_b in instance.segments
                ],
            })
            if instance.bbox_2d is not None:
                objects[-1]["bbox_2d"] = list(instance.bbox_2d)
        self._snapshot_sequence += 1
        result = {
            "snapshot_id": str(self._snapshot_sequence),
            "image_size": [width, height],
            "objects": objects,
        }
        self._latest_segmentation = copy.deepcopy(result)
        return result


    def project_instance_bbox(
        self,
        image_size: Sequence[int],
        *,
        classname: str,
        targetname: str | None = None,
        entity_index: int | None = None,
    ) -> ProjectedInstance | None:
        """Project one entity selected by an ``InstanceRef`` or YAML identity.

        Supply all three fields from :meth:`find_visible_instance_entities` for
        an exact current-map lookup. For YAML selection, omit ``entity_index`` and
        provide ``classname`` plus ``targetname``.
        """
        width, height = as_image_size(image_size)
        if classname not in _INSTANCE_BBOX_CLASSNAME_SET:
            raise ValueError(f"unsupported instance-bbox classname {classname!r}")
        if not isinstance(targetname, str):
            raise TypeError("targetname must be a string")
        selected_targetname = targetname
        if entity_index is not None and entity_index < 0:
            raise ValueError("entity_index must be non-negative or None")
        self._wait_for_player_view_ready()
        aspect_ratio = width / height
        vscript_entity_index = -1 if entity_index is None else entity_index
        output = self._command(
            "script PBench.ApiControl.PrintProjectedDeviceEntityBBox("
            f"{vscript_entity_index},{json.dumps(classname)},{json.dumps(selected_targetname)},"
            f"{aspect_ratio:.17g})",
            timeout=5.0,
        )
        payloads = extract_instance_bbox_batch(output)
        if not payloads:
            return None
        if len(payloads) != 1:
            raise RuntimeError("single-entity bbox projection returned multiple entities")
        payload = payloads[0]
        try:
            actual_entity_index = int(payload["entity_index"])
            actual_targetname = str(payload["targetname"])
            actual_classname = str(payload["classname"])
            segments = as_projected_segments(payload["segments"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"single-entity bbox response is malformed: {payload!r}") from exc
        if actual_classname != classname or actual_targetname != selected_targetname:
            raise RuntimeError("single-entity bbox identity verification failed")
        if entity_index is not None and actual_entity_index != entity_index:
            raise RuntimeError("single-entity bbox entity_index verification failed")
        return ProjectedInstance(
            instance_id=actual_entity_index,
            targetname=actual_targetname,
            classname=actual_classname,
            entity_index=actual_entity_index,
            segments=segments,
        )


    def project_instance_bboxes(
        self,
        image_size: Sequence[int],
        instances: Sequence[InstanceRef],
        *,
        batch_size: int = 2,
    ) -> tuple[ProjectedInstance, ...]:
        """Project ``instances`` in VScript batches of at most ``batch_size``.

        This is the efficient second-stage API for refs returned by
        :meth:`find_visible_instance_entities`. Every batch reads the player
        view once; stale refs are omitted from the returned tuple.
        """
        width, height = as_image_size(image_size)
        if not isinstance(batch_size, int) or batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        refs = tuple(instances)
        if not refs:
            return ()
        for ref in refs:
            if not isinstance(ref, InstanceRef):
                raise TypeError("instances must contain only InstanceRef values")
        self._wait_for_player_view_ready()
        expected = {(ref.entity_index, ref.classname, ref.targetname) for ref in refs}
        if len(expected) != len(refs):
            raise ValueError("instances must not contain duplicate identities")
        aspect_ratio = width / height
        projected: list[ProjectedInstance] = []
        emitted: set[tuple[int, str, str]] = set()
        for start in range(0, len(refs), batch_size):
            batch = refs[start : start + batch_size]
            vscript_refs = json.dumps(
                [[ref.entity_index, ref.classname, ref.targetname] for ref in batch],
                separators=(",", ":"),
            )
            output = self._command(
                "script PBench.ApiControl.PrintProjectedDeviceEntityBBoxes("
                f"{vscript_refs},{aspect_ratio:.17g})",
                timeout=5.0,
            )
            for payload in extract_instance_bbox_batch(output):
                try:
                    entity_index = int(payload["entity_index"])
                    classname = str(payload["classname"])
                    targetname = str(payload["targetname"])
                    segments = as_projected_segments(payload["segments"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError(
                        f"batched entity bbox response is malformed: {payload!r}"
                    ) from exc
                identity = (entity_index, classname, targetname)
                if identity not in expected:
                    raise RuntimeError(
                        f"batched entity bbox returned an unexpected identity {identity!r}"
                    )
                if identity in emitted:
                    raise RuntimeError(
                        f"batched entity bbox returned duplicate identity {identity!r}"
                    )
                emitted.add(identity)
                projected.append(ProjectedInstance(
                    instance_id=entity_index,
                    targetname=targetname,
                    classname=classname,
                    entity_index=entity_index,
                    segments=segments,
                ))
        return tuple(projected)
