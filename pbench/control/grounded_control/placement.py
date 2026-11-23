"""Extended cube-placement composites; state belongs to the core controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep, execution_command

import math
import time
from typing import Any, Mapping
from pbench.control.common.conditions import NearPoint
from pbench.control.common.geometry import Point3
from pbench.control.common.types import ControlResult, ControlConfig, PlayerPose, EntityRef
from pbench.control.controller.world_queries import held_object_label
from .interaction import _CUBE_CLASSNAMES


def _face_button_axis(self, center: Point3, cfg: ControlConfig) -> ControlResult:
    """Face toward or away from the button, whichever requires less yaw."""
    pose = self.read_pose()
    dx, dy = center[0] - pose.origin[0], center[1] - pose.origin[1]
    current = pose.eye_angles[1]
    if math.hypot(dx, dy) < 1e-6:
        target = current
    else:
        toward = math.degrees(math.atan2(dy, dx))
        target = min((toward, toward + 180.0),
                     key=lambda angle: abs((angle - current + 180.0) % 360.0 - 180.0))
    return self._aim_angles(target, 0.0, config=cfg)


def _align_held_cube(self, cube: EntityRef, button: EntityRef, cfg: ControlConfig) -> ControlResult:
    """Try at most N translation pulses, using cube/button center XY error.

    Exhaustion or unavailable target geometry ends refinement, not release.
    Player pose only converts the desired world displacement to WASD.
    """
    last_error = None
    for attempt in range(cfg.placement_max_adjustments + 1):
        held = self.get_held_entity()
        if held is None or held[0] != cube:
            return ControlResult(False, "held cube changed during placement", last_error)
        center = self.get_center(cube.targetname, cube.entity_index)
        target = self.get_center(button.targetname, button.entity_index)
        if center is None or target is None:
            return ControlResult(True, "placement geometry unavailable; dropping without further adjustment", last_error)
        dx, dy = target[0] - center[0], target[1] - center[1]
        last_error = math.hypot(dx, dy)
        if last_error <= cfg.placement_xy_tolerance:
            return ControlResult(True, "cube center aligned with button center", last_error)
        if attempt == cfg.placement_max_adjustments:
            break
        yaw = math.radians(self.read_pose().eye_angles[1])
        forward = dx * math.cos(yaw) + dy * math.sin(yaw)
        right = dx * math.sin(yaw) - dy * math.cos(yaw)
        if abs(forward) >= abs(right):
            key, correction = ("w" if forward > 0 else "s"), abs(forward)
        else:
            key, correction = ("d" if right > 0 else "a"), abs(right)
        desired_duration = correction / cfg.walk_speed_units_per_s * 0.5
        if last_error > cfg.placement_tap_distance:
            duration = min(cfg.placement_coarse_hold_s, max(cfg.move_tap_duration, desired_duration))
        else:
            duration = min(cfg.move_tap_duration, max(0.01, desired_duration))
        self._tap_movement_keys({key}, duration_s=duration)
        execution_sleep(max(cfg.move_tap_interval, 0.05))
    return ControlResult(True, "cube adjustment limit reached; attempting drop", last_error)


def _wait_for_cube_release(self, cfg: ControlConfig) -> bool:
    deadline = time.monotonic() + cfg.placement_release_timeout_s
    while True:
        if self.get_held_entity() is None:
            return True
        if time.monotonic() >= deadline:
            return False
        execution_sleep(0.05)


def place_cube_on_button(
    self,
    button_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    min_interact_distance: float | None = None,
    placement_player_approach_distance_units: float | None = None,
    aim_height_offset: float | None = None,
    debug: bool = False,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Release the already-held cube on ``button_info``.

    The held-object state is checked before any movement: nothing held, or
    a non-cube object held, is rejected -- the E that would release a cube
    grabs whatever the view is centered on instead.

    ``button_info`` identifies a floor button. Pitch is leveled before coarse
    approach. Player distance stages the walk; the final fixed-view WASD pulses
    instead follow the held cube/button center XY error. Only an initially distant
    placement selects the nearer toward/away yaw target; nearby placement keeps
    yaw unchanged. Cube error selects coarse holds or fine taps. The cube is released
    after alignment or exhaustion of the correction budget and a short pause; no
    downward aiming or height/settling requirement is added. Held state must
    clear before returning. Refinement uses a fixed attempt budget and never
    blocks release just because the alignment tolerance was not reached.
    Geometry alignment does not guarantee the button's eventual pressed state.
    ``min_interact_distance`` is retained as an approach configuration bound;
    final cube alignment is not constrained to that player-distance interval.
    ``aim_height_offset`` is accepted for call compatibility but is unused.

    When ``debug`` is true, the selected button center is drawn as a small
    cyan ``DebugDrawBox`` cube for 20 seconds.
    """
    button = self._resolve_entity_argument(
        button_info,
        bbox_label,
        parameter_name="button_info",
        expected_prop_classes=(
            "prop_floor_button",
            "prop_floor_cube_button",
            "prop_floor_ball_button",
        ),
    )
    cfg = config or self.config
    held = self.get_held_entity()
    if held is None:
        return ControlResult(
            False,
            "cannot place a cube: nothing is held",
            rejected=True,
        )
    _held_ref, held_classname = held
    if held_classname not in _CUBE_CLASSNAMES:
        return ControlResult(
            False,
            "cannot place a cube: a "
            f"{held_object_label(held_classname)} is held, not a cube",
            rejected=True,
        )
    if min_interact_distance is None:
        min_interact_distance = cfg.cube_button_min_distance
    if placement_player_approach_distance_units is None:
        placement_player_approach_distance_units = cfg.placement_player_approach_distance_units
    if (
        not math.isfinite(min_interact_distance)
        or min_interact_distance < 0.0
    ):
        raise ValueError(
            "min_interact_distance must be a finite non-negative number"
        )
    if (
        not math.isfinite(placement_player_approach_distance_units)
        or placement_player_approach_distance_units <= 0.0
    ):
        raise ValueError("placement_player_approach_distance_units must be a finite positive number")
    if min_interact_distance >= placement_player_approach_distance_units:
        raise ValueError(
            "min_interact_distance must be smaller than "
            "placement_player_approach_distance_units"
        )
    if aim_height_offset is not None and (not math.isfinite(aim_height_offset) or aim_height_offset < 0.0):
        raise ValueError(
            "aim_height_offset must be a finite non-negative number"
        )

    if (isinstance(cfg.placement_max_adjustments, bool)
            or not isinstance(cfg.placement_max_adjustments, int)
            or cfg.placement_max_adjustments < 0):
        raise ValueError("placement_max_adjustments must be a non-negative integer")
    for name in ("placement_xy_tolerance", "placement_release_timeout_s",
                 "placement_face_distance", "placement_tap_distance", "placement_coarse_hold_s",
                 "move_tap_duration", "walk_speed_units_per_s"):
        value = getattr(cfg, name)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if cfg.placement_tap_distance <= cfg.placement_xy_tolerance:
        raise ValueError("placement_tap_distance must exceed placement_xy_tolerance")
    if cfg.placement_coarse_hold_s < cfg.move_tap_duration:
        raise ValueError("placement_coarse_hold_s must be at least move_tap_duration")
    if not math.isfinite(cfg.move_tap_interval) or cfg.move_tap_interval < 0:
        raise ValueError("move_tap_interval must be finite and non-negative")
    if not math.isfinite(cfg.placement_pre_drop_delay_s) or cfg.placement_pre_drop_delay_s < 0:
        raise ValueError("placement_pre_drop_delay_s must be finite and non-negative")

    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            "place_cube_on_button initial level_view failed: "
            f"{level_result.reason}",
        )

    self._debug(
        "place_cube_on_button: "
        f"placing already-held cube on button={button}"
    )

    button_center = self.get_center(button.targetname, button.entity_index)
    if button_center is None:
        return ControlResult(False, "placement button center is unavailable")

    self._debug(
        "place_cube_on_button: "
        f"button_center={button_center}, "
        f"min_interact_distance={min_interact_distance:g}, "
        f"placement_player_approach_distance_units={placement_player_approach_distance_units:g}"
    )
    if debug:
        center_x, center_y, center_z = button_center
        execution_command(self.console,
            "script "
            "DebugDrawBox("
            f"Vector({center_x:.17g},{center_y:.17g},{center_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),0,255,255,255,20.0)",
            timeout=1.0,
        )

    def distance_to_button(center: Point3, pose: PlayerPose) -> float:
        if cfg.walk_xy_only:
            return math.hypot(
                center[0] - pose.origin[0],
                center[1] - pose.origin[1],
            )
        return math.dist(center, pose.origin)

    pose = self.read_pose()
    initial_distance = distance_to_button(button_center, pose)
    if initial_distance > placement_player_approach_distance_units:
        move_result = self.move_to(
            button_center,
            terminal_condition=NearPoint(
                button_center, placement_player_approach_distance_units,
                xy_only=cfg.walk_xy_only,
            ),
            config=cfg,
            stop_on_arrival=False,
        )
        self._debug(
            "place_cube_on_button: coarse approach result="
            f"{move_result}"
        )
        if not move_result.ok:
            return ControlResult(
                False,
                "place_cube_on_button coarse move_to failed: "
                f"{move_result.reason}",
                move_result.final_distance,
            )

    # Player distance only stages the approach. Final positioning follows the cube.
    final_distance = distance_to_button(button_center, self.read_pose())
    if final_distance > placement_player_approach_distance_units * 2:
        return ControlResult(False, "player left the cube placement area", final_distance)
    if initial_distance > cfg.placement_face_distance:
        face_result = _face_button_axis(self, button_center, cfg)
        if not face_result.ok:
            return ControlResult(False, "placement horizontal facing failed: " + face_result.reason)
    alignment = _align_held_cube(self, _held_ref, button, cfg)
    final_distance = alignment.final_distance

    if cfg.placement_pre_drop_delay_s > 0:
        execution_sleep(cfg.placement_pre_drop_delay_s)
    held = self.get_held_entity()
    if held is None or held[0] != _held_ref:
        return ControlResult(False, "held cube changed before drop", final_distance)
    self.input_controller.interact()
    if not _wait_for_cube_release(self, cfg):
        return ControlResult(False, "cube release was not confirmed", final_distance)
    self._wait_after_instant_action(cfg)
    return ControlResult(
        True,
        "attempted to place held cube on button; " + alignment.reason,
        final_distance,
    )
