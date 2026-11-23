"""Engine queries bound by GameController."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep, execution_command

import json
import logging
import math
import time
from typing import Any, Callable, Mapping, Sequence
from pbench.control.common.geometry import Point3, as_image_xy, as_point3
from pbench.control.common.types import PlayerPose, EntityRef, MovementTarget
from pbench.control.perception.protocol import semantic_class_for
from pbench.profile import profile_section

# (command timeout, backoff before the attempt) per read_pose invocation.
# The pose poll runs at ~10 Hz inside move/aim control loops while the game
# is simulating, so an engine frame spike past the first timeout must be
# ridden out instead of killing the run; sequenced console markers keep a
# retry from ever consuming the timed-out command's late output.
POSE_QUERY_ATTEMPTS: tuple[tuple[float, float], ...] = tuple(
    (float(timeout_s), float(backoff_s))
    for timeout_s, backoff_s in profile_section("pose_query")["attempts"]
)
logger = logging.getLogger(__name__)


def read_pose(
    self, *, wait_for_view: bool = True, deadline: float | None = None,
    on_retry: Callable[[], None] | None = None,
) -> PlayerPose:
    """Read a pose within one budget, including view readiness and backoff.

    ``deadline`` is an absolute monotonic action deadline. ``on_retry`` lets
    a moving caller release its own keys as soon as feedback becomes unavailable.
    Protocol/connection errors propagate; only timeouts/unavailable poses retry.
    Healthy reads need one PoseJson command. Repair the view tracker only after
    the game explicitly reports an unavailable pose, when ``wait_for_view`` is set.
    """
    query_deadline = time.monotonic() + sum(t + b for t, b in POSE_QUERY_ATTEMPTS)
    if deadline is not None:
        query_deadline = min(query_deadline, deadline)
    needs_view_repair = False
    last_error: TimeoutError | None = None
    attempts = 0
    for timeout_s, backoff_s in POSE_QUERY_ATTEMPTS:
        remaining = query_deadline - time.monotonic()
        if remaining <= 0:
            break
        if backoff_s:
            execution_sleep(min(backoff_s, remaining))
        attempt_deadline = min(query_deadline, time.monotonic() + timeout_s)
        if attempt_deadline <= time.monotonic():
            break
        attempts += 1
        try:
            if needs_view_repair:
                self._wait_for_player_view_ready(
                    timeout_s=timeout_s, deadline=attempt_deadline,
                )
                needs_view_repair = False
            remaining = attempt_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("player view readiness exhausted the pose attempt")
            output = execution_command(self.console,
                "script printl(PBench.ApiControl.PoseJson())",
                timeout=remaining,
            )
            if time.monotonic() >= query_deadline:
                raise TimeoutError("pose response arrived after the query deadline")
            payload = self._extract_json(output)
            if not payload.get("ok") or not payload.get("view_ready"):
                needs_view_repair = wait_for_view
                raise TimeoutError("player pose is temporarily unavailable")
        except TimeoutError as exc:
            last_error = exc
            if on_retry is not None:
                on_retry()
            logger.warning("Pose query unavailable: attempt=%s remaining_s=%.3f reason=%s",
                           attempts, max(0.0, query_deadline - time.monotonic()), exc)
            continue
        try:
            return PlayerPose.from_payload(payload)
        except RuntimeError:
            self._debug(f"read_pose: rejected pose payload {payload!r}")
            raise
    raise TimeoutError(
        f"PoseJson unresponsive after {attempts} attempts "
        f"(query deadline/retries exhausted): {last_error}"
    ) from last_error


def get_center(
    self,
    targetname: str | None,
    entity_index: int | None,
) -> Point3 | None:
    """Return the current world-space bbox center of one identified entity.

    A non-empty ``targetname`` is resolved first; otherwise ``entity_index``
    is resolved. Return ``None`` if the selected entity no longer exists
    or its bbox cannot be read.
    """
    entity = EntityRef(targetname=targetname, entity_index=entity_index)

    output = execution_command(self.console,
        "script printl(PBench.ApiControl.GetEntityCenterJson("
        f"{json.dumps(entity.targetname)},{json.dumps(entity.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return None
    try:
        returned_targetname = str(payload["targetname"])
        returned_entity_index = int(payload["entity_index"])
        center = as_point3(payload["center"])
    except (KeyError, TypeError, ValueError) as exc:
        # Exception text may surface in agent-visible action feedback, so
        # the world-space payload stays in the debug log only.
        self._debug(f"entity-center response is incomplete: {payload!r}")
        raise RuntimeError("entity-center response is incomplete") from exc
    if entity.targetname is not None:
        identity_matches = returned_targetname == entity.targetname
    else:
        identity_matches = returned_entity_index == entity.entity_index
    if not identity_matches:
        self._debug(
            "entity-center response identity mismatch: "
            f"requested {entity!r}, "
            f"got {(returned_targetname, returned_entity_index)!r}"
        )
        raise RuntimeError("entity-center response identity mismatch")
    return center


def world_point_from_image_point(
    self,
    image_xy: Sequence[float],
    *,
    max_distance: float = 8192.0,
) -> Point3:
    """Resolve an aiming ray using the engine scene trace, not walk blockers.

    No recursive portal traversal or synthetic glass/grate/bridge blockers.
    Coordinates refer to the uncropped decision frame; no hit is a failure.
    """
    u, v = as_image_xy(image_xy)
    if not math.isfinite(max_distance) or max_distance <= 0.0:
        raise ValueError("max_distance must be a finite positive number")
    cfg = self.config
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.ImagePointTraceJson("
        f"{u:.17g},{v:.17g},{max_distance:.17g},"
        f"{cfg.image_horizontal_fov_deg:.17g},{cfg.image_aspect_ratio:.17g},false))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        raise RuntimeError("image-point ray cast failed: " + payload.get("reason", "no surface"))
    try:
        return as_point3(payload["hit_pos"])
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"aim ray-cast result is incomplete: {payload!r}")
        raise RuntimeError("ray-cast result is incomplete") from exc


def movement_target_from_image_point(
    self, image_xy: Sequence[float], *, max_distance: float = 8192.0,
) -> MovementTarget:
    """Resolve a ray without losing the identity of its nearest door."""
    u, v = as_image_xy(image_xy)
    if not math.isfinite(max_distance) or max_distance <= 0.0:
        raise ValueError("max_distance must be a finite positive number")

    output = execution_command(self.console,
        "script printl(PBench.ApiControl.ImagePointTraceJson("
        f"{u:.17g},{v:.17g},{max_distance:.17g}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        raise RuntimeError(
            "image-point ray cast failed: "
            f"{payload.get('reason', 'unknown reason')}"
        )
    try:
        door = EntityRef.from_value(payload["door"]) if payload.get("door") else None
        return MovementTarget(as_point3(payload["hit_pos"]), door)
    except (KeyError, TypeError, ValueError) as exc:
        # The payload carries absolute world coordinates (origin, hit_pos);
        # keep it out of exception text that can reach agent feedback.
        self._debug(f"ray-cast result is incomplete: {payload!r}")
        raise RuntimeError("ray-cast result is incomplete") from exc


def get_door_navigation(self, door: EntityRef) -> dict[str, Any]:
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.DoorNavigationJson("
        f"{json.dumps(door.targetname)},{json.dumps(door.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        raise RuntimeError("door state or geometry unavailable")
    try:
        identity = EntityRef.from_value(payload)
        if (door.targetname and identity.targetname != door.targetname) or (
            door.entity_index is not None and identity.entity_index != door.entity_index
        ):
            raise ValueError("identity mismatch")
        if not isinstance(payload["fully_open"], bool):
            raise ValueError("door state unavailable")
        corners = tuple(as_point3(point) for point in payload["corners"])
        if len(corners) != 8:
            raise ValueError("invalid geometry")
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"door navigation response is incomplete: {payload!r}")
        raise RuntimeError("door navigation response is incomplete") from exc
    # The registry's category is an internal entity/geometry grouping, and
    # older auto-registered airlocks report an empty value. Use the same
    # public semantic classifier as perception, without resolving by name
    # again: world-portal twins must retain their selected index and OBB.
    category = payload.get("category")
    if semantic_class_for("prop_testchamber_door", identity.targetname) == "pre_entrance_door":
        category = "pre_entrance_door"
    return {**payload, "category": category, "corners": corners}


# Friendly, state-neutral labels for the carryable classnames; agent-facing
# rejection reasons use these instead of engine classnames or targetnames.
HELD_OBJECT_LABELS = {
    "prop_weighted_cube": "cube",
    "prop_monster_box": "monster box",
    "npc_portal_turret_floor": "turret",
}


def held_object_label(classname: str) -> str:
    return HELD_OBJECT_LABELS.get(classname, "object")


def get_held_entity(self) -> tuple[EntityRef, str] | None:
    """Return the identity and classname of the object the player holds.

    The answer comes from the carryable devices' event-driven held flags
    (aggregated by ``PBench.Player.GetHeldEntity``). ``None`` means the
    hands are empty. This is a precondition read for the pickup, placement,
    throw, and portal-firing prechecks. Placement also polls it to confirm
    release before changing the view; pickup does not verify grab success.
    """
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.HeldEntityJson())",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return None
    try:
        targetname = str(payload["targetname"])
        entity_index = int(payload["entity_index"])
        classname = str(payload["classname"])
    except (KeyError, TypeError, ValueError) as exc:
        # The payload carries entity identities; keep it out of exception
        # text that can surface in agent-visible action feedback.
        self._debug(f"held-entity response is incomplete: {payload!r}")
        raise RuntimeError("held-entity response is incomplete") from exc
    if entity_index < 0 or not classname:
        self._debug(f"held-entity response is invalid: {payload!r}")
        raise RuntimeError("held-entity response is invalid")
    return (
        EntityRef(targetname=targetname or None, entity_index=entity_index),
        classname,
    )


def get_door_player_passed(
    self,
    door_info: EntityRef | Mapping[str, Any],
) -> bool | None:
    """Return whether the player has already crossed the door.

    Reads the door device's event-driven ``player_passed`` flag. ``None``
    means the flag could not be read (identity or script problems); the
    caller should fall back to its own logic rather than treat the door as
    unpassed.
    """
    entity = EntityRef.from_value(door_info)
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.DoorPlayerPassedJson("
        f"{json.dumps(entity.targetname)},{json.dumps(entity.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        self._debug(
            "door player_passed flag is unavailable: "
            f"reason={payload.get('reason')!r}"
        )
        return None
    try:
        returned_targetname = str(payload["targetname"])
        returned_entity_index = int(payload["entity_index"])
        player_passed = bool(payload["player_passed"])
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(
            f"door player_passed response is incomplete: {payload!r}"
        )
        raise RuntimeError(
            "door player_passed response is incomplete"
        ) from exc
    if entity.targetname is not None:
        identity_matches = returned_targetname == entity.targetname
    else:
        identity_matches = returned_entity_index == entity.entity_index
    if not identity_matches:
        self._debug(
            "door player_passed response identity mismatch: "
            f"requested {entity!r}, "
            f"got {(returned_targetname, returned_entity_index)!r}"
        )
        raise RuntimeError("door player_passed response identity mismatch")
    return player_passed
