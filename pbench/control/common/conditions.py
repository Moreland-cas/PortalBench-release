"""Terminal conditions: predicates that end the closed-loop walker.

A terminal condition consumes the freshest pose on every walker iteration
and answers one question: has this walk reached the state its caller
wanted? ``NearPoint`` keeps the classic distance-to-a-point stop test;
composites build their own closures over live engine geometry -- an
approach region in front of a portal, door, or staircase, or a ring around
a tractor-beam axis. The wall-clock bound stays with ``move_to``'s own
timeout, so conditions encode only success, never time.
"""

from __future__ import annotations

import math
from typing import Callable

from pbench.control.common.geometry import as_point3
from pbench.control.common.types import PlayerPose

TerminalCondition = Callable[[PlayerPose], bool]


class NearPoint:
    """Satisfied once the pose lies within ``tolerance`` of ``point``.

    ``xy_only`` mirrors the walker's ``walk_xy_only`` distance semantics so
    the stop test and the reported walk distance always agree. The
    tolerance stays readable as an attribute because composite tests assert
    the stopping distance their device passes to the walker.
    """

    def __init__(self, point, tolerance: float, *, xy_only: bool = True):
        self.point = as_point3(point)
        self.tolerance = float(tolerance)
        self.xy_only = bool(xy_only)

    def distance(self, pose: PlayerPose) -> float:
        if self.xy_only:
            return math.hypot(
                self.point[0] - pose.origin[0],
                self.point[1] - pose.origin[1],
            )
        return math.dist(self.point, pose.origin)

    def __call__(self, pose: PlayerPose) -> bool:
        return self.distance(pose) <= self.tolerance

    def __repr__(self) -> str:
        return (
            f"NearPoint(point={self.point!r}, tolerance={self.tolerance!r}, "
            f"xy_only={self.xy_only!r})"
        )
