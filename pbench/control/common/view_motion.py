"""Shared angular corrections and tick pacing for closed-loop controllers."""

from __future__ import annotations

import math
import time

from .execution_context import check_execution, execution_sleep
from .geometry import clamp
from .types import ControlConfig


def validate_view_config(cfg: ControlConfig) -> None:
    for name in ("view_query_interval_s", "view_query_near_error_deg",
                 "view_near_error_deg", "view_max_step_deg",
                 "mouse_degrees_per_unit", "tick_hz", "max_mouse_units_per_tick"):
        value = getattr(cfg, name)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if not math.isfinite(cfg.view_near_gain) or not 0 < cfg.view_near_gain <= 1:
        raise ValueError("view_near_gain must be in (0, 1]")


def apply_view_correction(input_controller, cfg: ControlConfig,
                          yaw_error: float, pitch_error: float, *,
                          deadline: float, single_tick: bool = False,
                          should_abort=None) -> str | None:
    """Apply a fresh, finite correction budget at the common control rate.

    Standalone aiming and walking turns use adaptive batches. Simultaneous
    position/view alignment samples every tick, using the same angular rate
    with a proportionally smaller budget. Slow I/O never creates catch-up
    inputs. A new pose always replaces the previous unsent correction.
    """
    coarse_ticks = max(1, round(cfg.view_query_interval_s * cfg.tick_hz))
    near = max(abs(yaw_error), abs(pitch_error)) < cfg.view_query_near_error_deg
    ticks = 1 if single_tick or near else coarse_ticks
    max_degrees = cfg.view_max_step_deg / coarse_ticks if single_tick else cfg.view_max_step_deg

    def correction(error, tolerance, sign):
        if abs(error) <= tolerance:
            return 0
        gain = cfg.view_near_gain if abs(error) < cfg.view_near_error_deg else 1.0
        degrees = clamp(error * gain, -max_degrees, max_degrees)
        units = round(sign * degrees / cfg.mouse_degrees_per_unit)
        limit = cfg.max_mouse_units_per_tick * ticks
        return int(clamp(units, -limit, limit))

    remaining_du = correction(yaw_error, cfg.yaw_tolerance_deg, cfg.yaw_mouse_sign)
    remaining_dv = correction(pitch_error, cfg.pitch_tolerance_deg, cfg.pitch_mouse_sign)
    for ticks_left in range(ticks, 0, -1):
        check_execution()
        if should_abort is not None and (reason := should_abort()):
            return reason
        tick_start = time.monotonic()
        if tick_start >= deadline:
            break
        du = round(remaining_du / ticks_left)
        dv = round(remaining_dv / ticks_left)
        if du or dv:
            input_controller.move_mouse(du, dv)
            remaining_du -= du
            remaining_dv -= dv
        delay = min(tick_start + 1.0 / cfg.tick_hz, deadline) - time.monotonic()
        if delay > 0:
            execution_sleep(delay)
    return None
