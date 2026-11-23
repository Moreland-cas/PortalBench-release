"""Movement capabilities bound by GameController; state belongs to the controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep

import math
import time
from dataclasses import replace
from typing import Sequence
from pbench.control.common.conditions import NearPoint, TerminalCondition
from pbench.control.common.progress import ProgressWindow
from pbench.control.common.geometry import as_image_xy, as_point3, shortest_angle_delta
from pbench.control.common.types import ControlResult, ControlConfig, PlayerPose
from pbench.control.common.view_motion import apply_view_correction, validate_view_config

def _tap_movement_keys(
    self,
    keys: set[str],
    *,
    duration_s: float,
) -> None:
    """Hold one or more WASD keys briefly, then release all of them.

    Multiple keys are pressed together so callers such as :meth:`move_to`
    can make a diagonal precision adjustment.  Releasing in ``finally``
    prevents an interrupted tap from leaving the player moving.
    """
    if not math.isfinite(duration_s) or duration_s < 0.0:
        raise ValueError("duration_s must be a finite non-negative number")
    movement_methods = {
        "w": (self.input_controller.start_moving_w, self.input_controller.end_moving_w),
        "a": (self.input_controller.start_moving_a, self.input_controller.end_moving_a),
        "s": (self.input_controller.start_moving_s, self.input_controller.end_moving_s),
        "d": (self.input_controller.start_moving_d, self.input_controller.end_moving_d),
    }
    invalid_keys = keys - movement_methods.keys()
    if invalid_keys:
        raise ValueError(f"unsupported movement keys: {sorted(invalid_keys)!r}")

    # A stable order makes debug traces deterministic; simultaneous key
    # state is still achieved before the duration sleep begins.
    ordered_keys = tuple(sorted(keys))
    started_keys = []
    try:
        for key in ordered_keys:
            started_keys.append(key)
            movement_methods[key][0]()
        execution_sleep(duration_s)
    finally:
        for key in reversed(started_keys):
            movement_methods[key][1]()


def wait(self, seconds: float) -> ControlResult:
    """Wait in wall-clock seconds without sending or changing input.

    The caller owns resume/pause. Benchmark execution resumes the game
    during this wait; direct callers retain any already-held input state.
    Zero seconds is a no-op.
    """
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise TypeError("seconds must be a number")
    try:
        seconds = float(seconds)
    except OverflowError as exc:
        raise ValueError("seconds must be a finite non-negative number") from exc
    if not math.isfinite(seconds) or seconds < 0.0:
        raise ValueError("seconds must be a finite non-negative number")
    if seconds > 0.0:
        execution_sleep(seconds)
    return ControlResult(True, f"waited for {seconds:.3f}s")


def move_to(
    self,
    point: Sequence[float],
    *,
    terminal_condition: TerminalCondition,
    timeout_s: float | None = None,
    config: ControlConfig | None = None,
    should_abort=None,
    stop_on_arrival: bool = False,
) -> ControlResult:
    """Walk the closed loop toward ``point`` until ``terminal_condition``.

    The walker first turns in place to face the target -- yaw only; pitch is
    deliberately never adjusted -- because holding W while misaligned would
    first carry the player away from the route. Once facing within
    ``yaw_tolerance_deg`` it walks and keeps steering every pose query, so
    drift and a target that moves mid-walk are still corrected. The
    terminal condition consumes the freshest pose before any input each
    iteration, so a pose already satisfying it -- near a point, inside an
    approach region -- completes the walk without turning or sending input,
    and a walk whose route crosses the region ends there instead of at the
    steering point. Pose polling is adaptive: coarse while farther than
    ``move_query_near_distance_units`` from the target, fine inside it.
    ``stop_on_arrival=False`` returns on region entry, preserving momentum
    for the next stage (keys are always released). True additionally waits
    for low horizontal speed inside the region, using measured ordinary-ground
    release drift to coast early. This is not a gel/airborne physics model.
    """
    target = as_point3(point)
    cfg = config or self.config
    if not callable(terminal_condition):
        raise TypeError("terminal_condition must be callable")
    if timeout_s is None:
        timeout_s = cfg.move_approach_timeout_s
    if not math.isfinite(timeout_s) or timeout_s <= 0.0:
        raise ValueError("timeout_s must be a finite positive number")
    validate_view_config(cfg)
    for name in ("move_release_drift_time_s", "move_settle_speed_units_per_s", "move_settle_time_s"):
        if not math.isfinite(getattr(cfg, name)) or getattr(cfg, name) <= 0:
            raise ValueError(f"{name} must be finite and positive")

    deadline = time.monotonic() + timeout_s
    last_distance: float | None = None
    progress = None
    phase = None
    first_query = True
    settle_origin = None
    settle_since = None
    pressed_keys: set[str] = set()
    movement_methods = {
        "w": (self.input_controller.start_moving_w, self.input_controller.end_moving_w),
        "a": (self.input_controller.start_moving_a, self.input_controller.end_moving_a),
        "s": (self.input_controller.start_moving_s, self.input_controller.end_moving_s),
        "d": (self.input_controller.start_moving_d, self.input_controller.end_moving_d),
    }

    def set_pressed_keys(desired_keys: set[str]) -> None:
        for key in sorted(pressed_keys - desired_keys):
            movement_methods[key][1]()
            pressed_keys.remove(key)
        for key in sorted(desired_keys - pressed_keys):
            pressed_keys.add(key)
            movement_methods[key][0]()

    def yaw_error_for_pose(pose: PlayerPose) -> float:
        dx = target[0] - pose.origin[0]
        dy = target[1] - pose.origin[1]
        if math.hypot(dx, dy) <= 1e-6:
            return 0.0
        desired_yaw = math.degrees(math.atan2(dy, dx))
        return shortest_angle_delta(desired_yaw, pose.eye_angles[1])

    try:
        while time.monotonic() < deadline:
            if should_abort is not None and (reason := should_abort()):
                return ControlResult(False, reason, last_distance)
            try:
                pose = self.read_pose(
                    wait_for_view=first_query, deadline=deadline,
                    on_retry=lambda: set_pressed_keys(set()),
                )
            except TimeoutError:
                if time.monotonic() >= deadline:
                    break
                raise
            first_query = False
            if time.monotonic() >= deadline:
                break
            if should_abort is not None and (reason := should_abort()):
                return ControlResult(False, reason, last_distance)
            if cfg.walk_xy_only:
                distance = math.hypot(
                    target[0] - pose.origin[0],
                    target[1] - pose.origin[1],
                )
            else:
                distance = math.dist(target, pose.origin)
            last_distance = distance
            now = time.monotonic()
            velocity = getattr(pose, "velocity", None)
            speed = None if velocity is None else math.hypot(*velocity[:2])
            located = terminal_condition(pose)
            if located:
                set_pressed_keys(set())
                settled = speed is not None and speed <= cfg.move_settle_speed_units_per_s
                if speed is None:
                    # Older runtimes: require a released-key observation window.
                    if settle_origin is None or math.dist(pose.origin[:2], settle_origin[:2]) > 1:
                        settle_origin, settle_since = pose.origin, now
                    settled = now - settle_since >= cfg.move_settle_time_s
                if not stop_on_arrival or settled:
                    return ControlResult(True, "arrival region reached" if not stop_on_arrival
                                         else "arrival region reached and horizontal motion settled", distance)
            else:
                settle_origin = settle_since = None

            # The measured 29-unit coast at 175 unit/s gives an effective
            # displacement/velocity time of 0.166 s. Recompute from live
            # velocity, only within the calibrated normal-ground speed band.
            coast = located and stop_on_arrival
            if (stop_on_arrival and velocity is not None
                    and cfg.move_settle_speed_units_per_s < speed <= cfg.walk_speed_units_per_s * 1.05
                    and abs(velocity[2]) <= cfg.move_settle_speed_units_per_s):
                predicted = replace(pose, origin=tuple(
                    pose.origin[i] + velocity[i] * cfg.move_release_drift_time_s if i < 2
                    else pose.origin[i] for i in range(3)))
                coast = coast or terminal_condition(predicted)
            if coast:
                set_pressed_keys(set())
                # Coasting is bounded by the same overall deadline; do not
                # mistake friction's deceleration for blocked walking.
                phase = None
                execution_sleep(min(cfg.move_query_interval_near_s,
                               max(0.0, deadline - now)))
                continue

            yaw_error = yaw_error_for_pose(pose)
            turning = abs(yaw_error) > cfg.yaw_tolerance_deg
            current_phase = ("turn" if turning else
                             "near" if distance <= cfg.move_query_near_distance_units else "far")
            if current_phase != phase:
                phase = current_phase
                progress = ProgressWindow(
                    cfg.view_no_progress_timeout_s if turning else cfg.move_no_progress_timeout_s,
                    cfg.view_min_progress_deg if turning else
                    cfg.move_min_progress_near_units if phase == "near" else cfg.move_min_progress_far_units,
                )
            error = abs(yaw_error) if turning else distance
            if progress.stalled(time.monotonic(), error):
                return ControlResult(False, f"move_to no progress during {phase} phase", distance)

            if turning:
                # Share aiming's speed, damping, and tick pacing; leave pitch
                # untouched and retain the walk's deadline/abort checks.
                set_pressed_keys(set())
                reason = apply_view_correction(
                    self.input_controller, cfg, yaw_error, 0.0,
                    deadline=deadline, should_abort=should_abort,
                )
                if reason is not None:
                    return ControlResult(False, reason, distance)
                continue
            if stop_on_arrival and distance <= cfg.move_tap_radius:
                # Bound near-target drive pulses; coast/settle is checked above.
                set_pressed_keys(set())
                self._tap_movement_keys(
                    {"w"},
                    duration_s=min(cfg.move_tap_duration,
                                   max(1.0 / cfg.tick_hz, distance / (2 * cfg.walk_speed_units_per_s)),
                                   max(0.0, deadline - time.monotonic())),
                )
                execution_sleep(min(cfg.move_tap_interval,
                               max(0.0, deadline - time.monotonic())))
            else:
                set_pressed_keys({"w"})
                interval = (
                    cfg.move_query_interval_far_s
                    if distance > cfg.move_query_near_distance_units
                    else cfg.move_query_interval_near_s
                )
                if distance < cfg.move_tap_radius:
                    # Fine sampling without releasing drive at intermediate
                    # waypoints; narrow arrival regions must not be skipped.
                    interval = min(interval, max(1.0 / cfg.tick_hz,
                                                 distance / (2 * cfg.walk_speed_units_per_s)))
                execution_sleep(min(interval, max(0.0, deadline - time.monotonic())))

        return ControlResult(
            False,
            "move_to timed out before the terminal condition was met",
            last_distance,
        )
    finally:
        set_pressed_keys(set())


def align_pose(
    self, point: Sequence[float], *, yaw_deg: float | None = None,
    face_point: Sequence[float] | None = None, pitch_deg: float = 0.0,
    tolerance: float = 12.0, terminal_condition: TerminalCondition | None = None,
    timeout_s: float | None = None, config: ControlConfig | None = None,
    should_abort=None, pose_guard=None, stop_on_arrival: bool = True,
) -> ControlResult:
    """Internal planar pose alignment using simultaneous WASD and mouse input.

    Exactly one of absolute ``yaw_deg`` and a world ``face_point`` is required.
    A face point determines horizontal yaw from each fresh player position;
    pitch is specified separately. ``terminal_condition`` accepts position
    only, allowing actions to align anywhere in a valid region. Without one,
    use XY distance to ``point``. This is local control, not obstacle planning.
    ``pose_guard`` may return an abort reason before any input in a new space.
    By default success requires a stable released-key observation. Set
    ``stop_on_arrival=False`` for position/view alignment with nonzero speed;
    inputs are still released on return.
    """
    target = as_point3(point)
    facing = as_point3(face_point) if face_point is not None else None
    if (yaw_deg is None) == (facing is None):
        raise ValueError("specify exactly one of yaw_deg and face_point")
    cfg = config or self.config
    timeout_s = cfg.move_approach_timeout_s if timeout_s is None else timeout_s
    validate_view_config(cfg)
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be finite and positive")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be finite and non-negative")
    if (not all(math.isfinite(v) for v in (*target, *(facing or ()), pitch_deg))
            or yaw_deg is not None and not math.isfinite(yaw_deg)
            or not -89 <= pitch_deg <= 89):
        raise ValueError("pose targets must be finite and pitch within [-89, 89]")
    position_ok = terminal_condition or NearPoint(target, tolerance, xy_only=True)
    interval = 1.0 / cfg.tick_hz
    deadline = time.monotonic() + timeout_s
    distance = None
    phase = None
    progress = None
    settled_since = None
    settled_origin = None
    first_query = True
    pressed = set()
    methods = {key: (getattr(self.input_controller, f"start_moving_{key}"),
                     getattr(self.input_controller, f"end_moving_{key}"))
               for key in "wasd"}

    def set_keys(keys):
        for key in sorted(pressed - keys):
            methods[key][1]()
            pressed.remove(key)
        for key in sorted(keys - pressed):
            # Track before the call so a partially delivered key-down is
            # still released if the platform backend raises.
            pressed.add(key)
            methods[key][0]()

    try:
        while time.monotonic() < deadline:
            if should_abort is not None and (reason := should_abort()):
                return ControlResult(False, reason, distance)
            try:
                pose = self.read_pose(
                    wait_for_view=first_query, deadline=deadline,
                    on_retry=lambda: set_keys(set()),
                )
            except TimeoutError:
                if time.monotonic() >= deadline:
                    break
                raise
            first_query = False
            if time.monotonic() >= deadline:
                break
            if should_abort is not None and (reason := should_abort()):
                return ControlResult(False, reason, distance)
            if pose_guard is not None and (reason := pose_guard(pose)):
                return ControlResult(False, reason, distance, requires_observation=True)
            now = time.monotonic()
            if now >= deadline:
                break
            dx, dy = target[0] - pose.origin[0], target[1] - pose.origin[1]
            distance = math.hypot(dx, dy)
            desired_yaw = yaw_deg
            if facing is not None:
                fx, fy = facing[0] - pose.origin[0], facing[1] - pose.origin[1]
                desired_yaw = (math.degrees(math.atan2(fy, fx)) if math.hypot(fx, fy) > 1e-6
                               else pose.eye_angles[1])
            yaw_error = shortest_angle_delta(desired_yaw, pose.eye_angles[1])
            pitch_error = pitch_deg - pose.eye_angles[0]
            located = position_ok(pose)
            oriented = (abs(yaw_error) <= cfg.yaw_tolerance_deg
                        and abs(pitch_error) <= cfg.pitch_tolerance_deg)
            if located:
                set_keys(set())
            if located and oriented:
                if not stop_on_arrival:
                    return ControlResult(True, "pose aligned; motion preserved", distance)
                if (settled_since is not None and now - settled_since >= cfg.move_tap_interval
                        and math.dist(pose.origin[:2], settled_origin[:2]) <= 1.0):
                    return ControlResult(True, "pose aligned", distance)
                if settled_since is None:
                    settled_since = now
                settled_origin = pose.origin
                execution_sleep(min(interval, max(0, deadline - now)))
                continue
            settled_since = None
            settled_origin = None
            current_phase = "view" if located else "position"
            if current_phase != phase:
                phase = current_phase
                progress = ProgressWindow(
                    cfg.view_no_progress_timeout_s if located else cfg.move_no_progress_timeout_s,
                    cfg.view_min_progress_deg if located else cfg.move_min_progress_near_units)
            error = max(abs(yaw_error), abs(pitch_error)) if located else distance
            if progress.stalled(now, error):
                return ControlResult(False, f"align_pose no progress during {phase} phase", distance)
            if not located:
                yaw = math.radians(pose.eye_angles[1])
                forward = dx * math.cos(yaw) + dy * math.sin(yaw)
                right = dx * math.sin(yaw) - dy * math.cos(yaw)
                threshold = math.sqrt(2) - 1
                keys = set()
                if abs(forward) >= abs(right) * threshold:
                    keys.add("w" if forward >= 0 else "s")
                if abs(right) > abs(forward) * threshold:
                    keys.add("d" if right >= 0 else "a")
                set_keys(keys)
            # Re-sample position every tick, with the same angular budget as
            # standalone aiming; there is no separate door/movement turn rate.
            reason = apply_view_correction(
                self.input_controller, cfg, yaw_error, pitch_error,
                deadline=deadline, single_tick=True, should_abort=should_abort,
            )
            if reason is not None:
                return ControlResult(False, reason, distance)
            if not located and distance <= cfg.move_tap_radius:
                # Bleed translational speed near the target, while view
                # corrections continue in the same loop. Avoid coasting
                # across a narrow position region at full walking speed.
                speed = cfg.walk_speed_units_per_s / (3 if getattr(self, "_crouch_mode_active", False) else 1)
                pulse = min(cfg.move_tap_duration, max(interval, distance / (2 * speed)))
                execution_sleep(min(pulse, max(0, deadline - time.monotonic())))
                set_keys(set())
        return ControlResult(False, "align_pose timed out", distance)
    finally:
        set_keys(set())


def estimated_enter_hold_seconds(
    distance: float,
    hold_constant_s: float,
    cfg: ControlConfig,
) -> float:
    """Time one crossing/entry W hold from the live remaining distance.

    The distance term assumes top walking speed; the per-action constant
    carries everything else -- start-up acceleration, crossing overshoot,
    or a negative trim for a device that catches the player early -- and
    is tuned per device in the profile. A hold never goes below zero.
    """
    return max(0.0, distance / cfg.walk_speed_units_per_s + hold_constant_s)


def move_to_image_point(
    self,
    image_xy: Sequence[float],
    *,
    tolerance: float = 48.0,
    timeout_s: float | None = None,
    should_abort=None,
) -> ControlResult:
    """Walk straight to the world hit of a normalized image-space selection.

    The point is ray-cast against the current game view in VScript, so the
    camera pose used for unprojection is exactly the pose that produced the
    frame. This method does not plan around walls or project wall hits to
    a walkable floor. It faces the hit point, then delegates movement to
    the :meth:`move_to` walker, which stops on the near-point terminal
    condition.
    """
    if not math.isfinite(tolerance) or tolerance < 0.0:
        raise ValueError("tolerance must be a finite non-negative number")
    if timeout_s is None:
        timeout_s = self.config.move_approach_timeout_s
    if not math.isfinite(timeout_s) or timeout_s <= 0.0:
        raise ValueError("timeout_s must be a finite positive number")

    try:
        selection = self.movement_target_from_image_point(image_xy)
    except RuntimeError as exc:
        return ControlResult(False, str(exc))
    if selection.door is not None:
        return self.traverse_door_target(selection.door, timeout_s=timeout_s,
                                  should_abort=should_abort)
    target = selection.point
    u, v = as_image_xy(image_xy)
    self._debug(
        "move_to_image_point: "
        f"selected_image_point=({u:.6f}, {v:.6f}), target_world={target}"
    )
    return self.navigate_to_world_target(
        target, tolerance=tolerance, timeout_s=timeout_s, log_final_pose=True,
    )


def navigate_to_world_target(
    self, target, *, tolerance: float = 48.0, timeout_s: float | None = None,
    log_final_pose: bool = False,
) -> ControlResult:
    """Execute the precise walk after the image target has been resolved.

    The walker turns toward the target before stepping off and preserves
    pitch while moving. Level pitch before walking and after a successful walk;
    image-point resolution has already completed before any pitch changes.
    """
    target = as_point3(target)
    if not math.isfinite(tolerance) or tolerance < 0.0:
        raise ValueError("tolerance must be a finite non-negative number")
    if timeout_s is None:
        timeout_s = self.config.move_approach_timeout_s
    if not math.isfinite(timeout_s) or timeout_s <= 0.0:
        raise ValueError("timeout_s must be a finite positive number")

    level_result = self.level_view(config=self.config)
    if not level_result.ok:
        return ControlResult(
            False,
            f"move_to_image_point initial level_view failed: {level_result.reason}",
        )
    result = self.move_to(
        target,
        terminal_condition=NearPoint(
            target, tolerance, xy_only=self.config.walk_xy_only
        ),
        timeout_s=timeout_s,
        config=self.config,
        stop_on_arrival=True,
    )
    if log_final_pose:
        final_world = self.read_pose().origin
        self._debug(
            "move_to_image_point: "
            f"target_world={target}, final_world={final_world}, "
            f"final_xy_distance={math.dist(target[:2], final_world[:2]):.3f}, "
            f"final_world_distance={math.dist(target, final_world):.3f}"
        )
    if result.ok:
        level_result = self.level_view(config=self.config)
        if not level_result.ok:
            return ControlResult(
                False,
                "move_to_image_point post-movement level_view failed: "
                f"{level_result.reason}",
                result.final_distance,
            )
        return ControlResult(
            True,
            "image-point target region reached",
            result.final_distance,
        )
    return ControlResult(
        False,
        f"move_to_image_point move_to failed: {result.reason}",
        result.final_distance,
    )
