"""Extended portal composites and queries; state belongs to the core controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep, execution_command

import json
import math
import time
import uuid
from typing import Any, Literal, Mapping, Sequence, cast
from pbench.control.common.geometry import Point3, as_image_xy, as_point3
from pbench.control.common.types import ControlResult, ControlConfig, EntityRef
from pbench.control.controller.movement import estimated_enter_hold_seconds
from pbench.control.controller.world_queries import held_object_label
from pbench.control.perception.protocol import PORTAL_TOUCH_MARKER, PORTAL_TRAVERSABLE_MARKER

def get_portal_color(
    self,
    entity_info: EntityRef | Mapping[str, Any],
) -> Literal["blue", "orange"] | None:
    """Return the color of one live stock-model portal.

    VScript resolves a non-empty ``targetname`` first, otherwise it uses
    ``entity_index``.
    It determines the color synchronously from the portal model:
    ``portal1.mdl`` is blue and ``portal2.mdl`` is orange.  ``None``
    means that the entity vanished, is not a portal, or has an unsupported
    portal model.
    """
    entity = EntityRef.from_value(entity_info)
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.PortalColorForEntityJson("
        f"{json.dumps(entity.targetname)},{json.dumps(entity.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        self._debug(
            "get_portal_color: VScript query did not hit: "
            f"reason={payload.get('reason')!r}, "
            f"targetname={payload.get('targetname')!r}, "
            f"entity_index={payload.get('entity_index')!r}, "
            f"model={payload.get('model')!r}, payload={payload!r}"
        )
        return None

    try:
        returned_targetname = str(payload["targetname"])
        returned_entity_index = int(payload["entity_index"])
        color = str(payload["portal_color"]).lower()
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"portal-color response is incomplete: {payload!r}")
        raise RuntimeError("portal-color response is incomplete") from exc
    if entity.targetname is not None:
        identity_matches = returned_targetname == entity.targetname
    else:
        identity_matches = returned_entity_index == entity.entity_index
    if not identity_matches:
        self._debug(
            "portal-color response identity mismatch: "
            f"requested {entity!r}, "
            f"got {(returned_targetname, returned_entity_index)!r}"
        )
        raise RuntimeError("portal-color response identity mismatch")
    if color not in ("blue", "orange"):
        self._debug(
            f"portal-color response has unsupported color: {payload!r}"
        )
        raise RuntimeError("portal-color response has unsupported color")
    self._debug(
        "get_portal_color: resolved "
        f"color={color!r}, targetname={returned_targetname!r}, "
        f"entity_index={returned_entity_index}, model={payload.get('model')!r}"
    )
    return color  # type: ignore[return-value]


def get_portal_transform(
    self,
    portal_color: Literal["blue", "orange"],
) -> dict[str, Any] | None:
    """Return the live transform of the portal with the given gun color.

    VScript resolves the selected entity from its current portal snapshot
    and reads its live transform before responding.  The returned ``forward`` vector is the portal entity's
    local X axis, i.e. its opening normal.  ``None`` means that the portal
    is currently unavailable.
    """
    if portal_color not in ("blue", "orange"):
        raise ValueError(
            "portal_color must be either 'blue' or 'orange', "
            f"got {portal_color!r}"
        )

    output = execution_command(self.console,
        "script printl(PBench.ApiControl.PortalByColorJson("
        f"{json.dumps(portal_color)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        self._debug(
            "get_portal_transform: VScript query did not hit: "
            f"color={portal_color!r}, reason={payload.get('reason')!r}"
        )
        return None

    try:
        returned_color = str(payload["portal_color"]).lower()
        entity_index = int(payload["entity_index"])
        origin = as_point3(payload["origin"])
        forward = as_point3(payload["forward"])
    except (KeyError, TypeError, ValueError) as exc:
        # The transform payload carries the portal's absolute origin; keep it
        # in the debug log so it cannot ride into agent-visible feedback.
        self._debug(f"portal-transform response is incomplete: {payload!r}")
        raise RuntimeError("portal-transform response is incomplete") from exc
    if returned_color != portal_color or entity_index < 0:
        self._debug(
            "portal-transform response identity is invalid: "
            f"requested color={portal_color!r}, payload={payload!r}"
        )
        raise RuntimeError("portal-transform response identity is invalid")
    if not all(math.isfinite(component) for component in (*origin, *forward)):
        self._debug(
            f"portal-transform response contains non-finite values: {payload!r}"
        )
        raise RuntimeError("portal-transform response contains non-finite values")
    if math.dist((0.0, 0.0, 0.0), forward) <= 1e-6:
        self._debug(
            f"portal-transform response has a zero forward vector: {payload!r}"
        )
        raise RuntimeError("portal-transform response has a zero forward vector")

    transform = dict(payload)
    transform["portal_color"] = returned_color
    transform["entity_index"] = entity_index
    transform["origin"] = origin
    transform["forward"] = forward
    return transform


def _validate_portal_probe_args(
    portal_color: str, timeout_s: float, poll_interval_s: float,
) -> Literal["blue", "orange"]:
    if not isinstance(portal_color, str):
        raise TypeError("portal_color must be a string")
    normalized_color = portal_color.lower()
    if normalized_color not in ("blue", "orange"):
        raise ValueError(
            "portal_color must be either 'blue' or 'orange', "
            f"got {portal_color!r}"
        )
    if not math.isfinite(timeout_s) or timeout_s < 0.0:
        raise ValueError("timeout_s must be a finite non-negative number")
    if not math.isfinite(poll_interval_s) or poll_interval_s <= 0.0:
        raise ValueError("poll_interval_s must be finite and positive")
    return normalized_color


def _poll_portal_probe(
    self,
    script_call: str,
    expected_prefix: str,
    timeout_s: float,
    poll_interval_s: float,
) -> bool | None:
    """Send one detector probe and poll for its tokenized marker.

    Returns the probe's ``True``/``False`` verdict, or ``None`` when the
    deadline passed without a result (paused game or congested console).
    """
    self.console.send(script_call)
    deadline = time.monotonic() + timeout_s
    received = ""
    while time.monotonic() < deadline:
        received += self.console.poll_raw_text()
        marker_index = received.find(expected_prefix)
        if marker_index >= 0:
            value_start = marker_index + len(expected_prefix)
            if received.startswith("true", value_start):
                return True
            if received.startswith("false", value_start):
                return False
            if received.startswith("unknown", value_start):
                return None
        if len(received) > 8192:
            received = received[-4096:]
        execution_sleep(poll_interval_s)
    return None


def is_portal_traversable(
    self,
    portal_color: Literal["blue", "orange"],
    *,
    timeout_s: float = 0.5,
    poll_interval_s: float = 0.01,
) -> bool | None:
    """Return whether one colored portal belongs to a traversable pair.

    VScript performs a one-shot ``func_portal_detector`` probe and emits a
    tokenized asynchronous result.  The detector is disabled and destroyed
    in either result branch before this method returns.  The game must be
    simulating for entity I/O to advance; a paused game therefore times
    out and returns ``None`` (unknown).
    """
    normalized_color = _validate_portal_probe_args(
        portal_color, timeout_s, poll_interval_s)
    token = uuid.uuid4().hex
    result = _poll_portal_probe(
        self,
        "script PBench.ApiControl.ProbePortalTraversable("
        f"{json.dumps(normalized_color)},{json.dumps(token)})",
        f"{PORTAL_TRAVERSABLE_MARKER}{token}:",
        timeout_s,
        poll_interval_s,
    )
    if result is None:
        self._debug(
            "is_portal_traversable: timed out waiting for detector result: "
            f"color={normalized_color!r}, timeout_s={timeout_s:.3f}"
        )
    return result


def probe_portal_touch(
    self,
    portal_color: Literal["blue", "orange"],
    *,
    timeout_s: float = 0.5,
    poll_interval_s: float = 0.01,
) -> bool | None:
    """Probe detector contact at the color's tracked position.

    ``OnStartTouchPortal`` can fire for a hidden fizzler-cleared remnant.
    ``True`` therefore does not establish visible presence. The color-based
    query also respects confirmed negative snapshot presence; use the origin
    variant for raw evidence. ``None`` means unavailable, not a negative answer.
    """
    normalized_color = _validate_portal_probe_args(
        portal_color, timeout_s, poll_interval_s)
    token = uuid.uuid4().hex
    result = _poll_portal_probe(
        self,
        "script PBench.ApiControl.ProbePortalTouch("
        f"{json.dumps(normalized_color)},{json.dumps(token)})",
        f"{PORTAL_TOUCH_MARKER}{token}:",
        timeout_s,
        poll_interval_s,
    )
    if result is None:
        self._debug(
            "probe_portal_touch: timed out waiting for detector result: "
            f"color={normalized_color!r}, timeout_s={timeout_s:.3f}"
        )
    return result


def _format_probe_origin(origin) -> str:
    """Format one world point as three plain script-call arguments."""
    point = as_point3(origin)
    return ",".join(repr(float(component)) for component in point)


def probe_portal_touch_at(
    self,
    origin,
    *,
    timeout_s: float = 0.5,
    poll_interval_s: float = 0.01,
) -> bool | None:
    """Origin-based variant of :func:`probe_portal_touch` without State prechecks.

    The result is raw detector contact and can be true for invisible remnants.
    It must not override native lifecycle evidence in the portal snapshot.
    ``None`` means the probe was unavailable, not a negative answer.
    """
    _validate_portal_probe_args("blue", timeout_s, poll_interval_s)
    token = uuid.uuid4().hex
    result = _poll_portal_probe(
        self,
        "script PBench.ApiControl.ProbePortalTouchAt("
        f"{_format_probe_origin(origin)},{json.dumps(token)})",
        f"{PORTAL_TOUCH_MARKER}{token}:",
        timeout_s,
        poll_interval_s,
    )
    if result is None:
        self._debug(
            "probe_portal_touch_at: timed out waiting for detector result: "
            f"origin={tuple(as_point3(origin))!r}, timeout_s={timeout_s:.3f}"
        )
    return result


def probe_portal_traversable_at(
    self,
    origin,
    *,
    timeout_s: float = 0.5,
    poll_interval_s: float = 0.01,
) -> bool | None:
    """Origin-based variant of :func:`is_portal_traversable` without State prechecks.

    Returns whether the engine reports an active linked portal at the
    given world point; ``None`` means the probe timed out.
    """
    _validate_portal_probe_args("blue", timeout_s, poll_interval_s)
    token = uuid.uuid4().hex
    result = _poll_portal_probe(
        self,
        "script PBench.ApiControl.ProbePortalTraversableAt("
        f"{_format_probe_origin(origin)},{json.dumps(token)})",
        f"{PORTAL_TRAVERSABLE_MARKER}{token}:",
        timeout_s,
        poll_interval_s,
    )
    if result is None:
        self._debug(
            "probe_portal_traversable_at: timed out waiting for detector "
            f"result: origin={tuple(as_point3(origin))!r}, "
            f"timeout_s={timeout_s:.3f}"
        )
    return result


def scan_portals(self) -> list[dict[str, Any]]:
    """Live scan of prop_portal candidates, independent of State.

    Returns one ``{"portal_color", "entity_index", "origin"}`` record per
    color whose entity currently holds a usable origin. A nonzero origin
    does not establish visible presence; fizzler-cleared remnants retain it.
    """
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.PortalScanJson())",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    portals = payload.get("portals") if isinstance(payload, dict) else None
    if not isinstance(portals, list):
        return []
    records: list[dict[str, Any]] = []
    for item in portals:
        if not isinstance(item, dict):
            continue
        try:
            color = str(item["portal_color"]).lower()
            if color not in ("blue", "orange"):
                continue
            records.append({
                "portal_color": color,
                "entity_index": int(item["entity_index"]),
                "origin": as_point3(item["origin"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return records


def fire_portal_at(
    self,
    image_xy: Sequence[float],
    portal_color: str,
    *,
    world_target: Sequence[float] | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Aim at one frozen scene hit and immediately fire the requested color.

    Direct callers ray-cast the current image; rounds supply a world_target
    resolved from the decision frame. No surface hit or failed alignment
    prevents firing. A hit does not guarantee a portal-compatible surface.
    """
    as_image_xy(image_xy)
    cfg = config or self.config
    color = portal_color.lower()
    if color not in ("blue", "orange"):
        raise ValueError(
            "portal_color must be either 'blue' or 'orange', "
            f"got {portal_color!r}"
        )

    held = self.get_held_entity()
    if held is not None:
        _held_ref, held_classname = held
        return ControlResult(
            False,
            f"cannot fire a portal while holding a "
            f"{held_object_label(held_classname)}",
            rejected=True,
        )

    if world_target is not None:
        aim_result = self.aim_at(as_point3(world_target), config=cfg)
    else:
        aim_result = self.aim_at_image_point(image_xy, config=cfg)
    if not aim_result.ok:
        return ControlResult(
            False,
            f"fire_portal_at aim failed: {aim_result.reason}",
        )

    shoot = (self.input_controller.shoot_left if color == "blue"
             else self.input_controller.shoot_right)
    shoot()
    self._wait_after_instant_action(cfg)
    return ControlResult(True, f"attempted to fire {color} portal")


def _unit_vector(vector: Point3, *, name: str) -> Point3:
    """Return a normalized finite 3-D vector, rejecting a zero vector."""
    if not all(math.isfinite(component) for component in vector):
        raise ValueError(f"{name} must contain only finite components")
    length = math.sqrt(sum(component * component for component in vector))
    if length <= 1e-6:
        raise ValueError(f"{name} must not be zero")
    return tuple(component / length for component in vector)  # type: ignore[return-value]


def _floor_portal_approach_point(
    world_bbox_corners: Sequence[Point3],
    player_origin: Point3,
    clearance: float,
) -> tuple[Point3, tuple[Point3, ...]]:
    """Return an approach point outside a world-OBB's XY projection.

    ``world_bbox_corners`` comes directly from the same world-space OBB
    provider as instance segmentation.  Its XY convex hull is the floor
    portal's actual aperture boundary; no local-basis reconstruction is
    performed here.  The returned hull is also used by debug drawing.
    """
    if not math.isfinite(clearance) or clearance < 0.0:
        raise ValueError("portal_floor_clearance must be finite and non-negative")
    if len(world_bbox_corners) != 8:
        raise ValueError("world_bbox_corners must contain exactly eight points")

    # Monotonic-chain hull over the world OBB's XY projection.  Collapsing
    # the portal's thin normal-axis extent naturally leaves its aperture
    # rectangle (or a valid convex polygon for a slightly tilted portal).
    unique_xy = sorted({(point[0], point[1]) for point in world_bbox_corners})
    if len(unique_xy) < 3:
        raise ValueError("floor portal world bbox has a degenerate XY projection")

    def cross(origin_xy: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (
            (a[0] - origin_xy[0]) * (b[1] - origin_xy[1])
            - (a[1] - origin_xy[1]) * (b[0] - origin_xy[0])
        )

    lower: list[tuple[float, float]] = []
    for point in unique_xy:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 1e-6:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique_xy):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 1e-6:
            upper.pop()
        upper.append(point)
    hull_xy = tuple(lower[:-1] + upper[:-1])
    if len(hull_xy) < 3:
        raise ValueError("floor portal world bbox has an invalid XY hull")

    center = tuple(
        sum(point[axis] for point in world_bbox_corners) / len(world_bbox_corners)
        for axis in range(3)
    )  # type: ignore[return-value]
    hull = tuple((x, y, center[2]) for x, y in hull_xy)

    dx = player_origin[0] - center[0]
    dy = player_origin[1] - center[1]
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        dx, dy, length = 1.0, 0.0, 1.0
    unit_x, unit_y = dx / length, dy / length

    def cross_2d(a_x: float, a_y: float, b_x: float, b_y: float) -> float:
        return a_x * b_y - a_y * b_x

    distances: list[float] = []
    for index, edge_start in enumerate(hull):
        edge_end = hull[(index + 1) % len(hull)]
        edge_x = edge_end[0] - edge_start[0]
        edge_y = edge_end[1] - edge_start[1]
        denominator = cross_2d(unit_x, unit_y, edge_x, edge_y)
        if abs(denominator) <= 1e-6:
            continue
        offset_x = edge_start[0] - center[0]
        offset_y = edge_start[1] - center[1]
        ray_distance = cross_2d(offset_x, offset_y, edge_x, edge_y) / denominator
        edge_fraction = cross_2d(offset_x, offset_y, unit_x, unit_y) / denominator
        if ray_distance >= 0.0 and -1e-6 <= edge_fraction <= 1.0 + 1e-6:
            distances.append(ray_distance)
    if not distances:
        raise RuntimeError("floor portal bbox has no usable XY projection")
    boundary_distance = min(distances)
    distance = boundary_distance + clearance
    return (
        (center[0] + unit_x * distance, center[1] + unit_y * distance, center[2]),
        hull,
    )


# Approach-region margins, in Source units. A wall portal's region is its
# refined OBB's AABB inflated by the lateral margin on every axis, then
# stretched along the opening normal: a small tolerance behind the plane
# (standing in the aperture) and twice the stand-off distance out on the
# entry side. That hugs the portal's footprint instead of a wide
# interaction-radius disc. A floor portal's region is the band around its
# aperture hull.
_WALL_PORTAL_REGION_LATERAL_UNITS = 32.0
_WALL_PORTAL_REGION_BACK_UNITS = 16.0
_FLOOR_PORTAL_REGION_MARGIN_UNITS = 48.0


def _xy_distance_to_convex_polygon(
    point: Sequence[float],
    polygon: Sequence[Point3],
) -> float:
    """Planar distance from ``point`` to a convex XY polygon, 0 inside."""
    x, y = point[0], point[1]
    cross_values = []
    for index, start in enumerate(polygon):
        end = polygon[(index + 1) % len(polygon)]
        cross_values.append(
            (end[0] - start[0]) * (y - start[1])
            - (end[1] - start[1]) * (x - start[0])
        )
    inside = all(value >= 0.0 for value in cross_values) or all(
        value <= 0.0 for value in cross_values
    )
    if inside:
        return 0.0
    distances = []
    for index, start in enumerate(polygon):
        end = polygon[(index + 1) % len(polygon)]
        edge_x = end[0] - start[0]
        edge_y = end[1] - start[1]
        length_sq = edge_x * edge_x + edge_y * edge_y
        if length_sq <= 1e-9:
            distances.append(math.hypot(x - start[0], y - start[1]))
            continue
        t = (
            (x - start[0]) * edge_x + (y - start[1]) * edge_y
        ) / length_sq
        t = max(0.0, min(1.0, t))
        distances.append(
            math.hypot(x - (start[0] + edge_x * t), y - (start[1] + edge_y * t))
        )
    return min(distances)


def traverse_portal(
    self,
    portal_color: Literal["blue", "orange"],
    *,
    debug: bool = False,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Traverse the portal of the requested color.

    Both colored portal entities must exist with non-zero world origins,
    and a one-shot detector must confirm an active linked portal at the
    requested entry. ``portal_color`` is case-insensitive and always
    selects the entry.
    """
    if not isinstance(portal_color, str):
        raise TypeError("portal_color must be a string")
    normalized_color = portal_color.lower()
    if normalized_color not in ("blue", "orange"):
        raise ValueError(
            "portal_color must be either 'blue' or 'orange', "
            f"got {portal_color!r}"
        )
    entry_color = cast(Literal["blue", "orange"], normalized_color)
    exit_color: Literal["blue", "orange"] = (
        "orange" if entry_color == "blue" else "blue"
    )

    entry = self.get_portal_transform(entry_color)
    if entry is None or not any(entry["origin"]):
        return ControlResult(False, f"{entry_color} entry portal is unavailable")
    exit_portal = self.get_portal_transform(exit_color)
    if exit_portal is None or not any(exit_portal["origin"]):
        return ControlResult(False, f"{exit_color} exit portal is unavailable")
    if exit_portal["entity_index"] == entry["entity_index"]:
        return ControlResult(False, "entry and exit portal resolve to the same entity")
    traversable = self.is_portal_traversable(entry_color)
    if traversable is None:
        return ControlResult(False, "portal connectivity could not be confirmed")
    if not traversable:
        return ControlResult(
            False,
            f"{entry_color} portal is not part of an active traversable pair",
        )

    return self._traverse_portal_entry(
        entry,
        entry_color=entry_color,
        exit_portal=exit_portal,
        debug=debug,
        config=config,
        operation_name="traverse_portal",
        success_reason=f"attempted to traverse {entry_color} portal",
    )


def _traverse_portal_entry(
    self,
    entry: Mapping[str, Any],
    *,
    entry_color: Literal["blue", "orange"] | None = None,
    exit_portal: Mapping[str, Any] | None = None,
    debug: bool = False,
    config: ControlConfig | None = None,
    operation_name: str,
    success_reason: str,
) -> ControlResult:
    """Traverse one already selected portal entry.

    The approach leg's terminal condition is the entry-side approach
    region -- a wall portal's expanded box on its opening side, or the band
    around a floor portal's aperture -- so a player already at the portal
    proceeds straight to facing and the estimated crossing hold instead of
    backing away to a stand-off point first.
    """
    cfg = config or self.config

    try:
        entry_origin = as_point3(entry["origin"])
        entry_forward = self._unit_vector(
            as_point3(entry["forward"]), name="entry portal forward"
        )
        # Portal transforms are VScript wire payloads, so translate the
        # engine-native key at this boundary instead of exposing it.
        entry_identity = EntityRef(
            targetname=entry.get("targetname"),
            entity_index=entry.get("entity_index"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"entry portal transform is incomplete: {entry!r}")
        raise RuntimeError("entry portal transform is incomplete") from exc

    if entry_color is None:
        entry_color = self.get_portal_color(entry_identity)
    if entry_color is None:
        return ControlResult(False, "entry portal color is unavailable")
    exit_color: Literal["blue", "orange"] = (
        "orange" if entry_color == "blue" else "blue"
    )
    if exit_portal is None:
        exit_portal = self.get_portal_transform(exit_color)
    if exit_portal is None:
        return ControlResult(False, f"{exit_color} exit portal is unavailable")
    if not any(entry_origin) or not any(as_point3(exit_portal["origin"])):
        return ControlResult(False, "portal pair has a zero world origin")
    if exit_portal.get("entity_index") == entry_identity.entity_index:
        return ControlResult(False, "entry and exit portal resolve to the same entity")
    exit_forward = self._unit_vector(
        exit_portal["forward"], name="exit portal forward"
    )

    entry_is_floor = entry_forward[2] >= cfg.portal_floor_normal_z
    exit_is_floor = exit_forward[2] >= cfg.portal_floor_normal_z
    floor_hull: tuple[Point3, ...] | None = None
    world_bbox_corners = self.get_world_bbox_corners(entry_identity)
    if world_bbox_corners is None:
        return ControlResult(False, "portal world bbox is unavailable")
    if entry_is_floor:
        approach_point, floor_hull = self._floor_portal_approach_point(
            world_bbox_corners,
            self.read_pose().origin,
            cfg.portal_floor_clearance,
        )

        def approach_region(pose) -> bool:
            # Near the aperture -- on it or beside it -- counts as arrived;
            # standing over the hole is already entering it.
            return (
                _xy_distance_to_convex_polygon(pose.origin, floor_hull)
                <= _FLOOR_PORTAL_REGION_MARGIN_UNITS
            )

        entry_kind = "floor"
    else:
        approach_point = tuple(
            origin_component + forward_component * cfg.portal_approach_standoff_units
            for origin_component, forward_component in zip(
                entry_origin, entry_forward
            )
        )
        # The refined portal box is thin along the opening normal and spans
        # the aperture in width and height; the region inflates that AABB
        # laterally and stretches it along the normal so it covers the
        # stand-off and the approach space without reaching sideways.
        region_lo = [
            min(corner[axis] for corner in world_bbox_corners)
            - _WALL_PORTAL_REGION_LATERAL_UNITS
            for axis in range(3)
        ]
        region_hi = [
            max(corner[axis] for corner in world_bbox_corners)
            + _WALL_PORTAL_REGION_LATERAL_UNITS
            for axis in range(3)
        ]
        forward_axis = (
            0 if abs(entry_forward[0]) >= abs(entry_forward[1]) else 1
        )
        if entry_forward[forward_axis] >= 0.0:
            region_hi[forward_axis] += 2.0 * cfg.portal_approach_standoff_units
            region_lo[forward_axis] -= _WALL_PORTAL_REGION_BACK_UNITS
        else:
            region_lo[forward_axis] -= 2.0 * cfg.portal_approach_standoff_units
            region_hi[forward_axis] += _WALL_PORTAL_REGION_BACK_UNITS

        def approach_region(pose) -> bool:
            position = pose.origin
            return all(
                region_lo[axis] <= position[axis] <= region_hi[axis]
                for axis in range(3)
            )

        entry_kind = "normal-offset"

    self._debug(
        f"{operation_name}: "
        f"entry={entry_kind}, entry_origin={entry_origin}, "
        f"entry_forward={entry_forward}, approach_point={approach_point}, "
        f"exit_color={exit_color}, exit_forward={exit_forward}, "
        f"exit_is_floor={exit_is_floor}"
    )
    if debug:
        origin_x, origin_y, origin_z = entry_origin
        approach_x, approach_y, approach_z = approach_point
        execution_command(self.console,
            "script DebugDrawBox("
            f"Vector({origin_x:.17g},{origin_y:.17g},{origin_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),255,0,0,255,20.0)",
            timeout=1.0,
        )
        execution_command(self.console,
            "script DebugDrawBox("
            f"Vector({approach_x:.17g},{approach_y:.17g},{approach_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),0,255,0,255,20.0)",
            timeout=1.0,
        )
        if floor_hull is not None:
            for index, start in enumerate(floor_hull):
                end = floor_hull[(index + 1) % len(floor_hull)]
                execution_command(self.console,
                    "script DebugDrawLine("
                    f"Vector({start[0]:.17g},{start[1]:.17g},{start[2]:.17g}),"
                    f"Vector({end[0]:.17g},{end[1]:.17g},{end[2]:.17g}),"
                    "0,255,255,true,20.0)",
                    timeout=1.0,
                )

    walk_result = self.move_to(
        approach_point,
        terminal_condition=approach_region,
        config=cfg,
        stop_on_arrival=False,
    )
    if not walk_result.ok:
        return ControlResult(
            False,
            f"{operation_name} approach failed: {walk_result.reason}",
            walk_result.final_distance,
        )

    pose = self.read_pose()
    xy_distance = math.hypot(
        pose.origin[0] - entry_origin[0],
        pose.origin[1] - entry_origin[1],
    )
    if not entry_is_floor and xy_distance > cfg.portal_max_interact_distance:
        # Qualitative reason only: the engine-measured distance stays
        # supervisor-side (xy_distance below as final_distance).
        self._debug(
            f"{operation_name}: portal too far after approach: "
            f"xy_distance={xy_distance:.1f} > "
            f"{cfg.portal_max_interact_distance:.1f}"
        )
        return ControlResult(
            False,
            "portal is too far away after approach",
            xy_distance,
        )
    # The crossing hold is timed from the live remaining distance; the
    # per-action constant carries start-up and the overshoot past the plane.
    enter_duration_s = estimated_enter_hold_seconds(
        xy_distance, cfg.portal_enter_hold_constant_s, cfg
    )
    face_result = self.face_point(entry_origin, config=cfg)
    if not face_result.ok:
        return ControlResult(
            False,
            f"{operation_name} center alignment failed: {face_result.reason}",
            xy_distance,
        )

    self._debug(
        f"{operation_name}: "
        f"holding W for {enter_duration_s:.2f}s to cross {entry_kind} entry"
    )
    self._hold_movement_key("w", enter_duration_s)

    if exit_is_floor:
        self._debug(
            f"{operation_name}: floor exit; "
            f"holding {cfg.portal_floor_exit_strafe_key.upper()} for "
            f"{cfg.portal_floor_exit_strafe_duration_s:.2f}s"
        )
        self._hold_movement_key(
            cfg.portal_floor_exit_strafe_key,
            cfg.portal_floor_exit_strafe_duration_s,
        )

    self._debug(
        f"{operation_name}: waiting "
        f"{cfg.portal_post_traversal_level_pitch_delay_s:.2f}s before "
        "leveling pitch"
    )
    execution_sleep(cfg.portal_post_traversal_level_pitch_delay_s)
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"{operation_name} post-traversal level_view failed: "
            f"{level_result.reason}",
            xy_distance,
        )

    return ControlResult(
        True,
        success_reason
        + (" and sent the floor-exit strafe" if exit_is_floor else ""),
        xy_distance,
    )
