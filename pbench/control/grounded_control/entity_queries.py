"""Extended entity queries; state belongs to the core controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_command

import json
import math
from typing import Any, Mapping
from pbench.control.common.geometry import Point3, as_point3
from pbench.control.common.types import EntityRef


def get_entity_classname(
    self,
    entity_info: EntityRef | Mapping[str, Any],
) -> str | None:
    """Return the live Source classname of an identified entity."""
    entity = EntityRef.from_value(entity_info)
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.GetEntityClassnameJson("
        f"{json.dumps(entity.targetname)},{json.dumps(entity.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return None
    try:
        returned_targetname = str(payload["targetname"])
        returned_entity_index = int(payload["entity_index"])
        classname = str(payload["classname"])
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"entity-classname response is incomplete: {payload!r}")
        raise RuntimeError("entity-classname response is incomplete") from exc
    if entity.targetname is not None:
        identity_matches = returned_targetname == entity.targetname
    else:
        identity_matches = returned_entity_index == entity.entity_index
    if not identity_matches:
        self._debug(
            "entity-classname response identity mismatch: "
            f"requested {entity!r}, "
            f"got {(returned_targetname, returned_entity_index)!r}"
        )
        raise RuntimeError("entity-classname response identity mismatch")
    if not classname:
        self._debug(
            f"entity-classname response contains an empty classname: {payload!r}"
        )
        raise RuntimeError("entity-classname response contains an empty classname")
    return classname


def get_world_bbox_corners(
    self,
    entity_info: EntityRef | Mapping[str, Any],
) -> tuple[Point3, ...] | None:
    """Return an entity's eight oriented world-space bbox corners.

    This is the same VScript ``GetWorldBoundingBoxCorners`` geometry used
    by the instance-segmentation visibility and projection APIs.  A
    non-empty target name takes precedence over entity_index.  ``None`` means
    the entity disappeared or no complete world OBB is available.
    """
    entity = EntityRef.from_value(entity_info)
    output = execution_command(self.console,
        "script printl(PBench.ApiControl.GetEntityWorldBBoxJson("
        f"{json.dumps(entity.targetname)},{json.dumps(entity.entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return None
    try:
        returned_targetname = str(payload["targetname"])
        returned_entity_index = int(payload["entity_index"])
        raw_corners = payload["corners"]
        if not isinstance(raw_corners, list) or len(raw_corners) != 8:
            raise ValueError("corners must contain exactly eight points")
        corners = tuple(as_point3(corner) for corner in raw_corners)
    except (KeyError, TypeError, ValueError) as exc:
        self._debug(f"world-bbox response is incomplete: {payload!r}")
        raise RuntimeError("world-bbox response is incomplete") from exc
    if entity.targetname is not None:
        identity_matches = returned_targetname == entity.targetname
    else:
        identity_matches = returned_entity_index == entity.entity_index
    if not identity_matches:
        self._debug(
            "world-bbox response identity mismatch: "
            f"requested {entity!r}, "
            f"got {(returned_targetname, returned_entity_index)!r}"
        )
        raise RuntimeError("world-bbox response identity mismatch")
    if not all(math.isfinite(component) for corner in corners for component in corner):
        self._debug(
            f"world-bbox response contains non-finite values: {payload!r}"
        )
        raise RuntimeError("world-bbox response contains non-finite values")
    return corners
