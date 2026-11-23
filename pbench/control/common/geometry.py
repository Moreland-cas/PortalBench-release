"""Small, dependency-free validation and math helpers for control APIs."""

from __future__ import annotations

import math
from typing import Any, Sequence, TypeAlias


Point3: TypeAlias = tuple[float, float, float]
Point2: TypeAlias = tuple[float, float]


def as_point3(value: Sequence[float]) -> Point3:
    """Convert a three-component sequence to a float point."""
    if len(value) != 3:
        raise ValueError(f"expected a 3D point, got {value!r}")
    return float(value[0]), float(value[1]), float(value[2])


def as_image_xy(value: Sequence[float]) -> Point2:
    """Validate normalized image coordinates with a top-left origin."""
    if len(value) != 2:
        raise ValueError(f"expected a 2D image point, got {value!r}")
    u, v = float(value[0]), float(value[1])
    if not all(math.isfinite(component) for component in (u, v)):
        raise ValueError(f"image coordinates must be finite, got {value!r}")
    if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
        raise ValueError(f"image coordinates must be in [0, 1], got {value!r}")
    return u, v


def as_projected_image_xy(value: Sequence[float]) -> Point2:
    """Validate a finite projected point without constraining it to the frame."""
    if len(value) != 2:
        raise ValueError(f"expected a projected 2D point, got {value!r}")
    u, v = float(value[0]), float(value[1])
    if not all(math.isfinite(component) for component in (u, v)):
        raise ValueError(f"projected coordinates must be finite, got {value!r}")
    return u, v


def as_projected_segments(value: Any) -> tuple[tuple[Point2, Point2], ...]:
    """Validate view-frustum-clipped bbox wireframe segments."""
    if not isinstance(value, list) or len(value) > 12:
        raise TypeError("segments must be a list containing at most twelve edges")

    segments: list[tuple[Point2, Point2]] = []
    for raw_segment in value:
        if not isinstance(raw_segment, list) or len(raw_segment) != 2:
            raise TypeError("each projected segment must contain two endpoints")
        segments.append((
            as_projected_image_xy(raw_segment[0]),
            as_projected_image_xy(raw_segment[1]),
        ))
    return tuple(segments)


def as_image_size(value: Sequence[int]) -> tuple[int, int]:
    """Validate ``(width, height)`` for a game-frame-sized canvas."""
    if len(value) != 2:
        raise ValueError(f"image_size must be (width, height), got {value!r}")
    width, height = int(value[0]), int(value[1])
    if width <= 0 or height <= 0:
        raise ValueError(f"image dimensions must be positive, got {value!r}")
    return width, height


def shortest_angle_delta(target: float, current: float) -> float:
    """Return the signed shortest angular difference in degrees."""
    return (target - current + 180.0) % 360.0 - 180.0


def clamp(value: float, lo: float, hi: float) -> float:
    """Constrain ``value`` to the inclusive ``[lo, hi]`` range."""
    return max(lo, min(hi, value))
