"""Camera-space filtering and OBB projection, independent of the game transport."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from pbench.control.common.geometry import Point3, as_point3


BOX_EDGES = ((0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3),
             (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7))
BOX_FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
             (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def cross2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def convex_hull(points):
    points = sorted(set(points))
    halves = []
    for ordered in (points, points[::-1]):
        half = []
        for point in ordered:
            while len(half) >= 2 and cross2(half[-2], half[-1], point) <= 0:
                half.pop()
            half.append(point)
        halves.append(half[:-1])
    return halves[0] + halves[1]


def dot(a: Point3, b: Point3) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass(frozen=True)
class Camera:
    eye: Point3
    forward: Point3
    right: Point3
    up: Point3
    horizontal_tan: float
    vertical_tan: float

    @property
    def horizontal_fov_degrees(self) -> float:
        return math.degrees(2.0 * math.atan(self.horizontal_tan))

    @property
    def vertical_fov_degrees(self) -> float:
        return math.degrees(2.0 * math.atan(self.vertical_tan))

    @classmethod
    def from_payload(cls, payload: dict, aspect: float) -> Camera:
        fov = float(payload["fov"])
        if not math.isfinite(fov) or not 0 < fov < 180:
            raise ValueError("invalid camera FOV")
        vectors = [as_point3(payload[key]) for key in ("eye", "forward", "right", "up")]
        if not all(math.isfinite(v) for vector in vectors for v in vector):
            raise ValueError("invalid camera vector")
        for basis in vectors[1:]:
            if not math.isclose(dot(basis, basis), 1.0, abs_tol=0.002):
                raise ValueError("invalid camera basis")
        tan = math.tan(math.radians(fov) / 2)
        return cls(*vectors, tan, tan / aspect)

    def local(self, point: Point3) -> Point3:
        delta = tuple(p - e for p, e in zip(point, self.eye))
        return dot(delta, self.right), dot(delta, self.up), dot(delta, self.forward)

    def corner_mask(self, corners: Sequence[Point3], max_distance: float, mode: str) -> int:
        distances = [sum((p - e) ** 2 for p, e in zip(point, self.eye)) for point in corners]
        indices = [min(range(8), key=distances.__getitem__)] if mode == "nearest_corner" else range(8)
        mask = 0
        for index in indices:
            x, y, z = self.local(corners[index])
            if (0.001 ** 2 < distances[index] <= max_distance ** 2 and z > 0.001
                    and abs(x) <= z * self.horizontal_tan
                    and abs(y) <= z * self.vertical_tan):
                mask |= 1 << index
        return mask

    def clipped_faces(self, corners: Sequence[Point3]) -> list[list[Point3]]:
        """Clip OBB faces in camera space, retaining intersections inside faces."""
        local = [self.local(point) for point in corners]
        planes = ((0, 0, 1, -0.01), (1, 0, self.horizontal_tan, 0),
                  (-1, 0, self.horizontal_tan, 0), (0, 1, self.vertical_tan, 0),
                  (0, -1, self.vertical_tan, 0))
        faces = []
        for face in BOX_FACES:
            polygon = [local[i] for i in face]
            for nx, ny, nz, offset in planes:
                clipped = []
                for a, b in zip(polygon, polygon[1:] + polygon[:1]):
                    da = nx * a[0] + ny * a[1] + nz * a[2] + offset
                    db = nx * b[0] + ny * b[1] + nz * b[2] + offset
                    if da >= 0:
                        clipped.append(a)
                    if (da < 0) != (db < 0):
                        t = da / (da - db)
                        clipped.append(tuple(x + (y - x) * t for x, y in zip(a, b)))
                polygon = clipped
            if polygon:
                faces.append(polygon)
        return faces

    def project_bounds(self, corners: Sequence[Point3]) -> tuple[float, float, float, float] | None:
        points = [(min(1.0, max(0.0, 0.5 + 0.5 * p[0] / p[2] / self.horizontal_tan)),
                   min(1.0, max(0.0, 0.5 - 0.5 * p[1] / p[2] / self.vertical_tan)))
                  for face in self.clipped_faces(corners) for p in face]
        if not points:
            return None
        return (min(p[0] for p in points), min(p[1] for p in points),
                max(p[0] for p in points), max(p[1] for p in points))

    def visibility_samples(self, corners: Sequence[Point3], max_distance: float,
                           mode: str = "all_corners") -> tuple[Point3, ...]:
        """At most eight deterministic, screen-distributed points on the OBB surface."""
        if mode == "nearest_corner":
            mask = self.corner_mask(corners, max_distance, mode)
            return tuple(point for i, point in enumerate(corners) if mask & (1 << i))
        triangles = []
        projected = []
        for polygon in self.clipped_faces(corners):
            screen = [(p[0] / p[2], p[1] / p[2]) for p in polygon]
            projected.extend(screen)
            for i in range(1, len(polygon) - 1):
                triangles.append(([screen[j] for j in (0, i, i + 1)],
                                  [polygon[j] for j in (0, i, i + 1)]))
        hull = convex_hull(projected)
        if len(hull) < 3:
            return ()
        center = tuple(sum(p[i] for p in hull) / len(hull) for i in range(2))
        pool = [center]
        for a, b in zip(hull, hull[1:] + hull[:1]):
            for t in (0.0, 0.5):
                pool.append(tuple(center[i] * 0.2 + (a[i] * (1 - t) + b[i] * t) * 0.8
                                  for i in range(2)))
        # Perspective-correct interpolation maps each screen point onto the
        # nearest bbox face, including thin/degenerate boxes without an inverse.
        candidates = []
        for point in dict.fromkeys(pool):
            depths = []
            for (a, b, c), vertices in triangles:
                area = cross2(a, b, c)
                if abs(area) < 1e-14:
                    continue
                weights = (cross2(point, b, c) / area, cross2(a, point, c) / area,
                           cross2(a, b, point) / area)
                if min(weights) >= -1e-9:
                    depths.append(1 / sum(w / v[2] for w, v in zip(weights, vertices)))
            if not depths:
                continue
            z = min(depths)
            delta = tuple(z * (point[0] * self.right[i] + point[1] * self.up[i]
                               + self.forward[i]) for i in range(3))
            if dot(delta, delta) <= max_distance ** 2:
                candidates.append((point, tuple(self.eye[i] + delta[i] for i in range(3))))
        selected = []
        while candidates and len(selected) < 8:
            index = 0 if not selected else max(range(len(candidates)), key=lambda i: min(
                sum((a - b) ** 2 for a, b in zip(candidates[i][0], chosen[0]))
                for chosen in selected))
            selected.append(candidates.pop(index))
        return tuple(world for _, world in selected)

    def project_box(self, corners: Sequence[Point3]) -> tuple:
        points = [self.local(point) for point in corners]
        planes = ((0, 0, 1, -0.01), (1, 0, self.horizontal_tan, 0),
                  (-1, 0, self.horizontal_tan, 0), (0, 1, self.vertical_tan, 0),
                  (0, -1, self.vertical_tan, 0))
        segments = []
        for first, second in BOX_EDGES:
            a, b = points[first], points[second]
            for nx, ny, nz, offset in planes:
                da = nx * a[0] + ny * a[1] + nz * a[2] + offset
                db = nx * b[0] + ny * b[1] + nz * b[2] + offset
                if da < 0 and db < 0:
                    break
                if da < 0 or db < 0:
                    t = da / (da - db)
                    intersection = tuple(x + (y - x) * t for x, y in zip(a, b))
                    if da < 0:
                        a = intersection
                    else:
                        b = intersection
            else:
                segments.append(tuple((
                    round(min(1.0, max(0.0, 0.5 + 0.5 * p[0] / p[2] / self.horizontal_tan)), 4),
                    round(min(1.0, max(0.0, 0.5 - 0.5 * p[1] / p[2] / self.vertical_tan)), 4),
                ) for p in (a, b)))
        return tuple(segments)


def world_corners(value: object) -> tuple[Point3, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != 8:
        raise ValueError("OBB must contain eight corners")
    corners = tuple(as_point3(point) for point in value)
    if not all(math.isfinite(v) for point in corners for v in point):
        raise ValueError("OBB contains non-finite coordinates")
    return corners


def compact_world_bbox(corners: Sequence[Point3]) -> dict:
    """Encode an ordered OBB as its center and three world-space half axes."""
    corners = world_corners(corners)
    return {
        "center": [round(sum(point[i] for point in corners) / 8, 3) for i in range(3)],
        "half_axes": [
            [round((corners[index][i] - corners[0][i]) / 2, 3) for i in range(3)]
            for index in (4, 2, 1)
        ],
    }
