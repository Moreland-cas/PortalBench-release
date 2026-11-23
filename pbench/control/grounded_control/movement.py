"""Extended movement conveniences; state belongs to the core controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep, execution_command

import math
from typing import Any, Literal, Mapping, Sequence
from pbench.control.common.conditions import NearPoint
from pbench.control.common.geometry import Point3, clamp
from pbench.control.common.types import ControlResult, ControlConfig, EntityRef, PlayerPose
from pbench.control.controller.movement import estimated_enter_hold_seconds


def _hold_movement_key(self, key: Literal["w", "a", "d"], duration_s: float) -> None:
    """Hold exactly one movement key, releasing it even on interruption."""
    methods = {
        "w": (self.input_controller.start_moving_w, self.input_controller.end_moving_w),
        "a": (self.input_controller.start_moving_a, self.input_controller.end_moving_a),
        "d": (self.input_controller.start_moving_d, self.input_controller.end_moving_d),
    }
    start, end = methods[key]
    start()
    try:
        execution_sleep(duration_s)
    finally:
        end()


# Stair-climb geometry margins, in Source units. The original apron depth
# still locates the two side-entry points. Within the stair-width strip
# parallel to local X, walk directly to the landing without apron stops.
# Outside it, approach the player's side first, then steer toward an inset
# point until entering the strip. The landing margin clears the last step.
_STAIR_APRON_DEPTH_UNITS = 102.0
_STAIR_APRON_MOVE_TOLERANCE_UNITS = 48.0
_STAIR_TARGET_INSET_UNITS = 12.0
_STAIR_LANDING_MARGIN_UNITS = 64.0
_STAIR_MOVE_TOLERANCE_UNITS = 48.0


def _obb_local_axes(
    corners: Sequence[Point3],
) -> tuple[Point3, tuple[Point3, Point3, Point3], tuple[float, float, float]] | None:
    """Return ``(center, unit axes, extents)`` in the entity's local order.

    ``GetWorldBoundingBoxCorners`` orders corners as ``product(x, y, z)`` with
    z varying fastest, so indices 4-7 sit on the local +X face, indices
    2/3/6/7 on the local +Y face, and odd indices on the local +Z face (the
    same convention as ``compact_world_bbox``). The face-centroid differences
    recover the signed world directions and extents of the authored local
    axes. Local +X is the direction each entity class was authored with:
    stairs ascend it, test-chamber doors face it, and a tractor beam
    transports along it -- composites key off it instead of guessing from
    edge lengths.
    """
    if len(corners) != 8:
        return None
    center = tuple(sum(corner[i] for corner in corners) / 8.0 for i in range(3))
    face_pairs = (
        ((0, 1, 2, 3), (4, 5, 6, 7)),  # local X
        ((0, 1, 4, 5), (2, 3, 6, 7)),  # local Y
        ((0, 2, 4, 6), (1, 3, 5, 7)),  # local Z
    )
    unit_axes = []
    extents = []
    for low_ids, high_ids in face_pairs:
        low = tuple(
            sum(corners[index][axis] for index in low_ids) / 4.0
            for axis in range(3)
        )
        high = tuple(
            sum(corners[index][axis] for index in high_ids) / 4.0
            for axis in range(3)
        )
        extent = math.dist(low, high)
        if extent <= 1.0:
            return None
        unit_axes.append(tuple((high[axis] - low[axis]) / extent for axis in range(3)))
        extents.append(extent)
    return (  # type: ignore[return-value]
        center,
        (unit_axes[0], unit_axes[1], unit_axes[2]),
        (extents[0], extents[1], extents[2]),
    )


def climb_stairs(
    self,
    stair_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Walk up one explicitly selected staircase along its long axis.

    Recover signed local axes from the live world OBB. The infinite strip
    between its local +/-Y faces includes the apron and stair footprint:
    players already within that width walk straight to the landing in one
    move_to call. There is no intermediate stop at the base or top step.
    Players outside the strip approach the original side-entry point first,
    then, if still outside, steer into the apron toward an inset target.
    Entry into the strip is sufficient; reaching the apron center is not
    required. move_to owns yaw steering; pitch is leveled after arrival.
    Obstructions still fail through move_to's bounded progress/timeout checks.
    """
    stair = self._resolve_entity_argument(
        stair_info,
        bbox_label,
        parameter_name="stair_info",
        expected_prop_classes=("func_door",),
    )
    prop_class = self.get_entity_classname(stair)
    if prop_class != "func_door":
        return ControlResult(
            False,
            "selected entity is not a staircase func_door",
        )
    if stair.targetname is not None and not stair.targetname.startswith("stairs"):
        return ControlResult(
            False,
            "selected func_door is not named as a stair",
        )
    corners = self.get_world_bbox_corners(stair)
    frame = _obb_local_axes(corners) if corners is not None else None
    if frame is None:
        return ControlResult(False, "staircase world bbox is unavailable")
    center, (unit_climb, cross_y, unit_up), (run, width, rise) = frame
    half_run = run * 0.5
    half_width = width * 0.5
    cfg = config or self.config
    apron_floor = tuple(unit_up[i] * (-rise * 0.5) for i in range(3))
    top = tuple(
        center[i] + unit_climb[i] * (half_run + _STAIR_LANDING_MARGIN_UNITS)
        for i in range(3)
    )

    def local_xy(origin: Sequence[float]) -> tuple[float, float]:
        offset = tuple(origin[i] - center[i] for i in range(3))
        return (
            sum(offset[i] * unit_climb[i] for i in range(3)),
            sum(offset[i] * cross_y[i] for i in range(3)),
        )

    def inside_strip(pose: PlayerPose) -> bool:
        _, lateral = local_xy(pose.origin)
        return abs(lateral) <= half_width + 1e-6

    apron_mid_along = -half_run - _STAIR_APRON_DEPTH_UNITS * 0.5
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"climb_stairs initial level_view failed: {level_result.reason}",
        )
    pose = self.read_pose()
    if not inside_strip(pose):
        # Preserve the two authored side-entry targets. Only lateral position
        # chooses the side; along-axis distance never forces an apron detour.
        _, player_lateral = local_xy(pose.origin)
        side = -1.0 if player_lateral < 0.0 else 1.0
        side_point = tuple(
            center[i]
            + unit_climb[i] * apron_mid_along
            + cross_y[i] * (side * half_width)
            + apron_floor[i]
            for i in range(3)
        )
        near_side_point = NearPoint(
            side_point,
            _STAIR_APRON_MOVE_TOLERANCE_UNITS,
            xy_only=cfg.walk_xy_only,
        )
        side_result = self.move_to(
            side_point,
            terminal_condition=lambda pose: (
                near_side_point(pose) or inside_strip(pose)
            ),
            config=config,
            stop_on_arrival=False,
        )
        if not side_result.ok:
            return ControlResult(
                False,
                f"climb_stairs approach to the stair apron edge failed: "
                f"{side_result.reason}",
                side_result.final_distance,
            )
        if not inside_strip(self.read_pose()):
            # Aim inside the width instead of at its edge, so finite pose
            # sampling cannot leave us just outside. Cap the inset for narrow
            # stairs; the strip, rather than the target point, ends this leg.
            inset = min(_STAIR_TARGET_INSET_UNITS, half_width * 0.5)
            entry_point = tuple(
                side_point[i] - cross_y[i] * side * inset for i in range(3)
            )
            entry_result = self.move_to(
                entry_point, terminal_condition=inside_strip, config=config,
                stop_on_arrival=False,
            )
            if not entry_result.ok:
                return ControlResult(
                    False,
                    f"climb_stairs entry into the stair apron failed: "
                    f"{entry_result.reason}",
                    entry_result.final_distance,
                )
    climb_result = self.move_to(
        top,
        terminal_condition=NearPoint(
            top,
            _STAIR_MOVE_TOLERANCE_UNITS,
            xy_only=cfg.walk_xy_only,
        ),
        config=config,
        stop_on_arrival=True,
    )
    if not climb_result.ok:
        return ControlResult(
            False,
            f"climb_stairs climb to the stair top failed: "
            f"{climb_result.reason}",
            climb_result.final_distance,
        )
    level_result = self.level_view(config=config)
    if not level_result.ok:
        return ControlResult(
            False,
            f"climb_stairs level_view failed: {level_result.reason}",
        )
    return ControlResult(
        True,
        f"attempted to climb selected staircase "
        f"(run {run:.0f} units, rise {rise:.0f} units)",
        climb_result.final_distance,
    )


def traverse_door(
    self,
    door_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
    timeout_s: float | None = None,
    should_abort=None,
) -> ControlResult:
    """Approach a centerline entry point, then traverse the selected door.

    Door state does not suppress the bounded crossing attempt. Every attempt
    ends the decision round so old-space image targets cannot execute afterward.
    """
    door = self._resolve_entity_argument(
        door_info, bbox_label, parameter_name="door_info",
        expected_prop_classes=("prop_testchamber_door",),
    )
    return self.traverse_door_target(door, config=config, timeout_s=timeout_s,
                              should_abort=should_abort)


# Tractor-beam entry tuning. The entry ring is one tunable hyperparameter:
# the perpendicular distance from the beam axis, on either side -- the
# anchor already sits on whichever side the player's eye is -- inside which
# the approach leg is complete. The entry hold is timed from the live
# axis distance and judged from the next observation, never from the
# controller.
_BEAM_ENTRY_STANDOFF_UNITS = 100.0
_BEAM_REGION_MARGIN_UNITS = 32.0
# The trigger fires on hull contact, so containment allows one hull half-width
# and a volume whose lowest point clears the standing hull cannot be entered
# by walking at all.
_BEAM_CONTAINMENT_HULL_UNITS = 16.0
_BEAM_HULL_HEIGHT_UNITS = 72.0


def _point_in_obb_frame(
    point: Point3,
    center: Point3,
    axes: tuple[Point3, Point3, Point3],
    halves: tuple[float, float, float],
    margin: float,
) -> bool:
    """Return whether ``point`` lies inside an OBB inflated by ``margin``."""
    offset = tuple(point[i] - center[i] for i in range(3))
    for index in range(3):
        coordinate = sum(offset[i] * axes[index][i] for i in range(3))
        if abs(coordinate) > halves[index] + margin:
            return False
    return True


def _axis_perpendicular_distance(
    origin: Point3,
    center: Point3,
    axis: Point3,
    half_length: float,
) -> float:
    """Perpendicular distance from ``origin`` to the axis segment."""
    offset = tuple(origin[i] - center[i] for i in range(3))
    along = clamp(
        sum(offset[i] * axis[i] for i in range(3)),
        -half_length,
        half_length,
    )
    closest = tuple(center[i] + axis[i] * along for i in range(3))
    return math.dist(origin, closest)


def enter_funnel(
    self,
    beam_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    debug: bool = False,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Walk into one explicitly selected tractor beam.

    The beam's live world OBB supplies the route, split by orientation. The
    transport axis is the entity's local +X, recovered from the corner
    ordering -- the same authored convention stairs ascend and doors face,
    not an edge-length guess. The anchor is the axis point nearest the
    player's eye, clamped to the beam's length -- at eye height on a
    vertical beam, not on the ground: the approach walks toward a stand-off
    at one fixed distance from the axis along the anchor-to-eye ray, and
    its terminal condition is the entry ring -- perpendicular distance to
    the axis within one standoff-plus-margin on either side, because the
    anchor already follows whichever side the eye is on. A volume that
    sits entirely above the standing hull is refused. Containment in the
    beam is checked before the approach as well as after it: a player
    already inside the beam is done, and steering mid-carry would only
    leave the view chasing the axis. The entry hold is timed from the live
    axis distance. Like every composite the pickup itself is never
    verified here.

    When ``debug`` is true, the entry stand-off is shown as a small green
    ``DebugDrawBox`` cube for 20 seconds.
    """
    beam = self._resolve_entity_argument(
        beam_info,
        bbox_label,
        parameter_name="beam_info",
        expected_prop_classes=("trigger_tractorbeam",),
    )
    prop_class = self.get_entity_classname(beam)
    if prop_class != "trigger_tractorbeam":
        return ControlResult(
            False,
            "selected entity is not a tractor beam trigger_tractorbeam",
        )
    cfg = config or self.config
    corners = self.get_world_bbox_corners(beam)
    frame = _obb_local_axes(corners) if corners is not None else None
    if frame is None:
        return ControlResult(False, "beam world bbox is unavailable")
    center, (axis, _cross_a, _cross_b), extents = frame
    halves = tuple(extent * 0.5 for extent in extents)
    beam_axes = (axis, _cross_a, _cross_b)
    pose = self.read_pose()
    player = pose.origin
    eye = pose.eye_position

    lowest_z = min(corner[2] for corner in corners)
    if lowest_z > player[2] + _BEAM_HULL_HEIGHT_UNITS:
        return ControlResult(
            False,
            "beam volume is above walking reach",
        )

    if _point_in_obb_frame(
        player,
        center,
        beam_axes,
        halves,
        _BEAM_CONTAINMENT_HULL_UNITS,
    ):
        # The player already stands in the beam: the entry is complete and
        # any further input would only steer mid-carry.
        return ControlResult(
            True,
            "attempted to walk into selected tractor beam",
        )

    # One rule for every orientation: the anchor is the axis point nearest
    # the player's eye (clamped to the beam's length), and the entry ray
    # runs from that anchor back out toward the eye. On a vertical beam the
    # anchor therefore sits at eye height, not on the ground.
    offset = tuple(eye[i] - center[i] for i in range(3))
    projection = sum(offset[i] * axis[i] for i in range(3))
    along_axis = clamp(projection, -halves[0], halves[0])
    anchor = tuple(center[i] + axis[i] * along_axis for i in range(3))
    outward = tuple(eye[i] - anchor[i] for i in range(3))
    outward_length = math.sqrt(
        sum(component * component for component in outward)
    )
    if outward_length <= 1e-6:
        return ControlResult(
            False,
            "beam entry direction is degenerate; the eye is on the beam axis",
        )
    unit_out = tuple(component / outward_length for component in outward)

    entry = tuple(
        anchor[i] + unit_out[i] * _BEAM_ENTRY_STANDOFF_UNITS
        for i in range(3)
    )
    if debug:
        entry_x, entry_y, entry_z = entry
        execution_command(self.console,
            "script "
            "DebugDrawBox("
            f"Vector({entry_x:.17g},{entry_y:.17g},{entry_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),0,255,0,255,20.0)",
            timeout=1.0,
        )
        self._debug("enter_funnel: drew debug box (green=entry stand-off)")

    def inside_beam_entry_ring(pose: PlayerPose) -> bool:
        return (
            _axis_perpendicular_distance(
                pose.origin, center, axis, halves[0]
            )
            <= _BEAM_ENTRY_STANDOFF_UNITS + _BEAM_REGION_MARGIN_UNITS
        )

    approach_result = self.move_to(
        entry,
        terminal_condition=inside_beam_entry_ring,
        config=config,
        stop_on_arrival=False,
    )
    pose_after = self.read_pose()
    if _point_in_obb_frame(
        pose_after.origin,
        center,
        beam_axes,
        halves,
        _BEAM_CONTAINMENT_HULL_UNITS,
    ):
        # The beam caught the player during the approach walk; the entry
        # is already complete and the hold would only steer mid-carry.
        return ControlResult(
            True,
            "attempted to walk into selected tractor beam",
            approach_result.final_distance,
        )
    if not approach_result.ok:
        return ControlResult(
            False,
            f"enter_funnel approach failed: {approach_result.reason}",
            approach_result.final_distance,
        )
    face_result = self.face_point(anchor, config=config)
    if not face_result.ok:
        return ControlResult(
            False,
            f"enter_funnel face_point failed: {face_result.reason}",
        )
    axis_distance = _axis_perpendicular_distance(
        pose_after.origin, center, axis, halves[0]
    )
    hold_s = estimated_enter_hold_seconds(
        axis_distance, cfg.beam_enter_hold_constant_s, cfg
    )
    self._hold_movement_key("w", hold_s)
    return ControlResult(
        True,
        "attempted to walk into selected tractor beam",
        approach_result.final_distance,
    )
