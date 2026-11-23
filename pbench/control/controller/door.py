"""Two-point door navigation; only pre-entrance crossings ignore coordinates."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep

import math
import time
from dataclasses import replace

from pbench.control.common.conditions import NearPoint
from pbench.control.common.types import ControlConfig, ControlResult, EntityRef
from pbench.control.common.geometry import as_point3

DOOR_CLEARANCE_UNITS = 64.0
DOOR_WAYPOINT_TOLERANCE_UNITS = 48.0


def _hold_forward(self, seconds, should_abort):
    """Preserve body-forward input across a coordinate jump; always release."""
    deadline = time.monotonic() + seconds
    self.input_controller.start_moving_w()
    try:
        while (remaining := deadline - time.monotonic()) > 0:
            if should_abort is not None and (reason := should_abort()):
                return ControlResult(False, reason, requires_observation=True)
            execution_sleep(min(0.05, remaining))
    finally:
        self.input_controller.end_moving_w()
    return ControlResult(True, "attempted door crossing; observe again",
                         requires_observation=True)


def traverse_door_target(self, door: EntityRef, *, timeout_s: float | None = None,
                         config: ControlConfig | None = None, should_abort=None):
    """Reach a centerline entry point, then a point behind the door.

    Intermediate arrival does not wait for zero speed. Pre-entrance doors
    cross a world-coordinate seam, so only those use a bounded forward hold.
    Every crossing attempt requests fresh observation to verify the effect.
    """
    cfg = config or self.config
    timeout_s = cfg.move_approach_timeout_s if timeout_s is None else timeout_s
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("door timeout must be finite and positive")
    deadline = time.monotonic() + timeout_s

    def remaining():
        return max(0.001, deadline - time.monotonic())

    def stopped():
        if should_abort is not None and (reason := should_abort()):
            return ControlResult(False, reason)
        if time.monotonic() >= deadline:
            return ControlResult(False, "door approach timed out")
        return None

    if (result := stopped()) is not None:
        return result
    data = self.get_door_navigation(door)
    if data.get("player_passed"):
        return ControlResult(False, "this door has already been passed; "
                             "the player is already on its inner side", rejected=True)
    corners = tuple(as_point3(point) for point in data["corners"])
    if len(corners) != 8:
        return ControlResult(False, "door world bbox is unavailable")
    center = tuple((corners[0][i] + corners[7][i]) / 2 for i in range(3))
    edges = [tuple(corners[j][i] - corners[0][i] for i in range(3))
             for j in (4, 2, 1)]
    extents = [math.sqrt(sum(v * v for v in edge)) for edge in edges]
    if min(extents) <= 1:
        return ControlResult(False, "door world bbox is degenerate")
    front, _, up = [tuple(v / length for v in edge)
                           for edge, length in zip(edges, extents)]
    if abs(front[2]) > 0.1 or abs(up[2]) < 0.9:
        return ControlResult(False, "door is not upright")
    if extents[1] <= 64:
        return ControlResult(False, "door opening is too narrow")
    half_depth = extents[0] / 2
    pose = self.read_pose()

    def point_at(depth):
        return tuple(center[i] + front[i] * depth if i < 2 else pose.origin[2]
                     for i in range(3))

    # Always use the selected entity's OBB, not a name lookup: elevator and
    # chamber doors can share a targetname while living in different spaces.
    entry = point_at(half_depth + DOOR_CLEARANCE_UNITS)
    result = self.move_to(
        entry, terminal_condition=NearPoint(entry, DOOR_WAYPOINT_TOLERANCE_UNITS),
        stop_on_arrival=False, timeout_s=remaining(), config=cfg,
        should_abort=should_abort)
    if not result.ok:
        return result
    if (result := stopped()) is not None:
        return result

    if data.get("category") == "pre_entrance_door":
        # Aim at this actual door's center, then hold a fixed time. No pose
        # query or world-coordinate steering is allowed once the hold starts.
        result = self.aim_at(center, config=replace(cfg, view_timeout_s=remaining()))
        if not result.ok:
            return result
        if (result := stopped()) is not None:
            return result
        duration = cfg.pre_entrance_crossing_hold_s
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("pre_entrance_crossing_hold_s must be finite and positive")
        budget = deadline - time.monotonic()
        result = _hold_forward(self, min(duration, budget), should_abort)
        if result.ok and duration > budget:
            return ControlResult(False, "door crossing input stopped at time budget",
                                 requires_observation=True)
        return result

    exit_point = point_at(-half_depth - DOOR_CLEARANCE_UNITS)
    result = self.move_to(
        exit_point, terminal_condition=NearPoint(exit_point, DOOR_WAYPOINT_TOLERANCE_UNITS),
        stop_on_arrival=False, timeout_s=remaining(), config=cfg,
        should_abort=should_abort)
    return ControlResult(result.ok, result.reason, result.final_distance,
                         requires_observation=True)
