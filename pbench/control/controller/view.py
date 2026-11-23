"""View capabilities bound by GameController; state belongs to the controller."""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Any, Literal, Mapping, Sequence
from pbench.control.common.progress import ProgressWindow
from pbench.control.common.geometry import as_image_xy, as_point3, clamp, shortest_angle_delta
from pbench.control.common.types import ControlResult, ControlConfig, EntityRef
from pbench.control.common.view_motion import apply_view_correction, validate_view_config

def level_view(
    self,
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Set pitch to horizontal while preserving the current yaw."""
    return _pitch_to(self, 0.0, config=config)


# Source's stable look-pitch range; asking beyond it never settles.
PITCH_LIMIT_DEG = 89.0


def _pitch_to(self, pitch_deg: float, *, config: ControlConfig | None = None,
              ) -> ControlResult:
    """Drive pitch to an absolute angle while preserving the current yaw."""
    pitch_deg = clamp(pitch_deg, -PITCH_LIMIT_DEG, PITCH_LIMIT_DEG)
    return self._aim_angles(None, pitch_deg, config=config)


def look_up(
    self,
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Raise the view to maximum upward pitch (looking at the ceiling)."""
    result = _pitch_to(self, -PITCH_LIMIT_DEG, config=config)
    if not result.ok:
        return ControlResult(False, f"look_up failed: {result.reason}")
    return ControlResult(True, "looking up at maximum pitch")


def look_down(
    self,
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Lower the view to maximum downward pitch (looking at the floor)."""
    result = _pitch_to(self, PITCH_LIMIT_DEG, config=config)
    if not result.ok:
        return ControlResult(False, f"look_down failed: {result.reason}")
    return ControlResult(True, "looking down at maximum pitch")


def face_point(
    self,
    point: Sequence[float],
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Face a point horizontally via :meth:`aim_at`.

    The target's XY coordinates determine yaw. Its Z coordinate is
    replaced with the current eye Z coordinate before calling
    :meth:`aim_at`, so the alignment target is horizontal and converges
    to level pitch rather than looking up or down at the point.
    """
    target = as_point3(point)
    pose = self.read_pose()
    horizontal_target = (target[0], target[1], pose.eye_position[2])
    return self.aim_at(horizontal_target, config=config)


def aim_at_entity(
    self,
    entity_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Aim the view at the current geometric center of an identified entity.

    ``entity_info`` uses ``{"targetname": str | None, "entity_index":
    int | None}``; a non-empty target name takes precedence. The view
    converges on the entity's live bbox center with both axes, straight
    from the current state: pitch is not leveled and nothing is walked.
    """
    entity = self._resolve_entity_argument(
        entity_info,
        bbox_label,
        parameter_name="entity_info",
    )
    center = self.get_center(entity.targetname, entity.entity_index)
    if center is None:
        return ControlResult(False, "aim_at_entity entity center is unavailable")
    result = self.aim_at(center, config=config)
    if not result.ok:
        return ControlResult(
            False,
            f"aim_at_entity aim failed: {result.reason}",
        )
    return ControlResult(True, "aiming at entity center")


def turn(
    self,
    direction: str,
    degrees: float,
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Turn ``degrees`` left, right, up, or down.

    ``direction`` is case-insensitive. The axes are decoupled: left/right
    turns adjust yaw and preserve pitch, up/down turns adjust pitch and
    preserve yaw, clamped to Source's stable look-pitch range. Returning
    the view to horizontal is :meth:`level_view`'s explicit job. An exact
    180-degree yaw request targets 179 degrees in one alignment to avoid
    the ambiguous sign at the shortest-angle wrap seam.
    """
    normalized_direction = direction.lower()
    if normalized_direction not in ("left", "right", "up", "down"):
        raise ValueError(
            "direction must be one of 'left', 'right', 'up', or 'down', "
            f"got {direction!r}"
        )
    if not math.isfinite(degrees) or degrees < 0.0:
        raise ValueError("degrees must be a finite non-negative number")

    yaw_degrees = 179.0 if degrees == 180.0 else degrees

    pose = self.read_pose()
    target_yaw = pose.eye_angles[1]
    target_pitch = pose.eye_angles[0]
    if normalized_direction == "left":
        target_yaw += yaw_degrees
    elif normalized_direction == "right":
        target_yaw -= yaw_degrees
    elif normalized_direction == "up":
        target_pitch -= degrees
    else:  # down
        target_pitch += degrees

    target_pitch = clamp(target_pitch, -PITCH_LIMIT_DEG, PITCH_LIMIT_DEG)
    angles = ((target_yaw, None) if normalized_direction in ("left", "right")
              else (None, target_pitch))
    # Fix tolerance from the requested delta once; do not shrink it as the
    # remaining error decreases. Keep precise callers' immutable config intact.
    cfg = config or self.config
    if (not math.isfinite(cfg.turn_tolerance_ratio)
            or not 0.0 < cfg.turn_tolerance_ratio <= 1.0
            or not math.isfinite(cfg.turn_min_tolerance_deg)
            or cfg.turn_min_tolerance_deg <= 0.0):
        raise ValueError("turn tolerance ratio must be in (0, 1] and minimum must be positive")
    tolerance = max(cfg.turn_tolerance_ratio * degrees, cfg.turn_min_tolerance_deg)
    turn_config = replace(cfg, yaw_tolerance_deg=tolerance,
                          pitch_tolerance_deg=tolerance, view_near_gain=1.0)
    result = self._aim_angles(*angles, config=turn_config)
    if not result.ok:
        return ControlResult(False, f"turn failed: {result.reason}")
    return ControlResult(
        True,
        f"turned {normalized_direction} {degrees:g} degrees",
    )


def aim_at(
    self,
    point: Sequence[float],
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Move the view until it points at a world-space point."""
    return _align_view(self, world_target=as_point3(point), config=config)


def aim_angles(self, yaw_deg, pitch_deg, *, config=None):
    """Internal absolute-angle alignment; None leaves that axis untouched."""
    return _align_view(self, target_angles=(yaw_deg, pitch_deg), config=config)


def _align_view(self, *, world_target=None, target_angles=None, config=None):
    """Sample adaptively and distribute each finite correction over control ticks."""
    cfg = config or self.config
    validate_view_config(cfg)
    if world_target is not None:
        for name in ("aim_reference_distance_units", "aim_reference_tolerance_deg",
                     "aim_min_tolerance_deg", "aim_max_tolerance_deg", "aim_moving_tolerance_deg",
                     "aim_moving_speed_threshold_units_per_s"):
            if not math.isfinite(getattr(cfg, name)) or getattr(cfg, name) <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if not cfg.aim_min_tolerance_deg <= cfg.aim_reference_tolerance_deg <= cfg.aim_max_tolerance_deg < 90:
            raise ValueError("aim tolerances must satisfy min <= reference <= max < 90")

    deadline = time.monotonic() + cfg.view_timeout_s
    progress = ProgressWindow(cfg.view_no_progress_timeout_s, cfg.view_min_progress_deg)
    first_query = True

    while time.monotonic() < deadline:
        try:
            pose = self.read_pose(wait_for_view=first_query, deadline=deadline)
        except TimeoutError:
            if time.monotonic() >= deadline:
                break
            raise
        first_query = False
        if time.monotonic() >= deadline:
            break
        step_cfg = cfg
        if world_target is not None:
            x, y, z = pose.eye_position
            dx, dy, dz = world_target[0] - x, world_target[1] - y, world_target[2] - z
            horizontal = math.hypot(dx, dy)
            if horizontal <= 1e-6 and abs(dz) <= 1e-6:
                return ControlResult(True, "already at target point")
            desired_yaw = math.degrees(math.atan2(dy, dx)) if horizontal > 1e-6 else None
            desired_pitch = clamp(math.degrees(math.atan2(-dz, horizontal)), -PITCH_LIMIT_DEG, PITCH_LIMIT_DEG)
            distance = math.hypot(horizontal, dz)
            offset = cfg.aim_reference_distance_units * math.tan(math.radians(cfg.aim_reference_tolerance_deg))
            tolerance = clamp(math.degrees(math.atan2(offset, distance)),
                              cfg.aim_min_tolerance_deg, cfg.aim_max_tolerance_deg)
            velocity = pose.velocity
            # Include vertical motion; slow movement keeps distance-based precision.
            if velocity is not None and math.hypot(*velocity) > cfg.aim_moving_speed_threshold_units_per_s:
                tolerance = cfg.aim_moving_tolerance_deg
            step_cfg = replace(cfg, yaw_tolerance_deg=tolerance, pitch_tolerance_deg=tolerance)
        else:
            desired_yaw, desired_pitch = target_angles
        yaw_error = (shortest_angle_delta(desired_yaw, pose.eye_angles[1])
                     if desired_yaw is not None else 0.0)
        pitch_error = (desired_pitch - pose.eye_angles[0]
                       if desired_pitch is not None else 0.0)
        if (abs(yaw_error) <= step_cfg.yaw_tolerance_deg
                and abs(pitch_error) <= step_cfg.pitch_tolerance_deg):
            return ControlResult(True, "view aligned")

        now = time.monotonic()
        if now >= deadline:
            break
        if progress.stalled(now, max(abs(yaw_error), abs(pitch_error))):
            return ControlResult(False, "view alignment made no progress")

        apply_view_correction(self.input_controller, step_cfg, yaw_error, pitch_error,
                              deadline=deadline)

    return ControlResult(False, "aim_at timed out")


def aim_at_image_point(
    self,
    image_xy: Sequence[float],
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Ray-cast an image point and track its fixed world-space surface hit.

    No hit is a failure. The target is resolved once, never recast mid-aim.
    """
    cfg = config or self.config
    as_image_xy(image_xy)
    try:
        target = self.world_point_from_image_point(image_xy)
    except RuntimeError as exc:
        return ControlResult(False, str(exc))

    result = self.aim_at(target, config=cfg)
    if result.ok:
        return ControlResult(True, "aimed at image point")
    return ControlResult(
        False,
        f"aim_at_image_point aim_at failed: {result.reason}",
    )
