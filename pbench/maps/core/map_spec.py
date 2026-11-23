from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import yaml

from pbench.paths import package_root
from pbench.maps.core.entity_policy import GEOMETRY_POLICIES, geometry_policy
from pbench.maps.core.predicate_expr import parse_predicate_expr


SPEC_DIR = package_root() / "maps" / "specs"


def map_identity_from_yaml(path: str | Path) -> tuple[str, str]:
    """Return normalized logical and Source map ids from a required map YAML."""
    map_yaml = Path(path).expanduser().resolve()
    with map_yaml.open("r", encoding="utf-8") as file:
        raw = yaml.safe_load(file)
    if not isinstance(raw, dict):
        raise TypeError(f"map YAML root must be a mapping: {map_yaml}")
    map_id = raw.get("map_id")
    if not isinstance(map_id, str) or not map_id.strip("/"):
        raise ValueError(f"map YAML must define non-empty string map_id: {map_yaml}")
    logical_id = map_id.strip("/")
    # PortalBench maps are mounted under the game's pbench_maps namespace.
    # A map spec may still override this with an explicit source_map_id.
    source_id = raw.get("source_map_id") or f"pbench_maps/{logical_id}"
    if not isinstance(source_id, str) or not source_id.strip("/"):
        raise ValueError(
            f"map YAML source_map_id must be a non-empty string: {map_yaml}"
        )
    return logical_id, source_id.strip("/")


def map_id_to_spec_path(map_id: str) -> Path:
    filename = _map_id_to_filename(map_id)
    return SPEC_DIR / filename


def load_map_spec(map_id: str, path: str | Path | None = None) -> dict[str, Any]:
    spec_path = Path(path) if path is not None else map_id_to_spec_path(map_id)
    if not spec_path.exists():
        raise FileNotFoundError(f"map spec YAML not found: {spec_path}")
    with spec_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if raw is None:
        raise ValueError(f"map spec YAML is empty: {spec_path}")
    if not isinstance(raw, dict):
        raise TypeError(f"map spec YAML root must be a mapping: {spec_path}")
    return normalize_map_spec(raw, map_id=map_id)


def normalize_map_spec(raw: dict[str, Any], *, map_id: str) -> dict[str, Any]:
    for section in ("entities", "geometry"):
        for _, item in _iter_named_items(raw.get(section, {})):
            if isinstance(item, dict) and "target_name" in item:
                raise ValueError(f"{section} must use targetname")
    spec_map_id = str(raw.get("map_id") or map_id)
    if spec_map_id != map_id:
        raise ValueError(f"map_id mismatch: session={map_id!r} yaml={spec_map_id!r}")

    aliases: dict[str, str] = {}
    entity_classes: dict[str, str] = {}
    entity_indexes: dict[str, int] = {}
    # active_when may reference entities/geometry declared later in the YAML,
    # so it is collected here and resolved only after every alias is known.
    pending_active_when: list[tuple[str, Any, dict[str, Any]]] = []
    entities = _normalize_entities(
        raw.get("entities", {}), aliases, entity_classes, entity_indexes, pending_active_when)
    geometry = _normalize_geometry(
        raw.get("geometry", {}), aliases, entity_classes, pending_active_when)
    for context, raw_when, normalized in pending_active_when:
        normalized["active_when"] = _normalize_active_when(raw_when, aliases, context)

    spec: dict[str, Any] = {
        "map_id": spec_map_id,
        "entities": entities,
        "seen": _normalize_seen(raw.get("seen", []), aliases, entity_classes, entity_indexes),
        "seen_gate": _normalize_seen_gate(raw.get("seen_gate"), aliases),
        "tick_interval": float(raw.get("tick_interval", 0.1)),
        "geometry": geometry,
        "triggers": _normalize_triggers(raw.get("triggers", []), aliases),
        "progress": _normalize_progress(raw.get("progress", []), aliases),
    }
    for field in ("plan", "plan_english"):
        if field in raw:
            if not isinstance(raw[field], str):
                raise ValueError(f"{field} must be a text block (string)")
            spec[field] = raw[field]
    if "analysis" in raw:
        declared = {item["name"] for item in [*entities, *geometry]}
        spec["analysis"] = _normalize_analysis(raw["analysis"], declared)
    if "static_graph" in raw:
        graph = raw["static_graph"]
        if not isinstance(graph, str):
            raise ValueError("static_graph must be a text block")
        declared = {item["name"] for item in [*entities, *geometry]}
        missing = set(re.findall(r"\{([^{}]+)\}", graph)) - declared
        if missing:
            raise ValueError(f"static_graph references unknown alias(es): {sorted(missing)}")
        spec["static_graph"] = graph
    if "debug" in raw:
        spec["debug"] = bool(raw["debug"])
    return spec


MECHANISMS = (
    "portal_connectivity", "momentum_transport", "property_transport",
    "surface_state", "launch_or_force",
)
CONSTRAINTS = (
    "time_window", "state_maintenance_or_release", "resource_reconfiguration",
    "in_motion_operation", "lifecycle_or_hazard",
)


def _normalize_analysis(value: Any, declared: set[str]) -> dict[str, Any]:
    """Validate offline annotations without turning missing draft fields into negatives."""
    if not isinstance(value, dict):
        raise ValueError("analysis must be a mapping")
    allowed = {"annotation_status", "mechanisms", "constraints", "dependency_chains"}
    if set(value) - allowed:
        raise ValueError(f"unknown analysis keys: {sorted(set(value) - allowed)}")
    status = value.get("annotation_status", "unreviewed")
    if status not in ("unreviewed", "reviewed"):
        raise ValueError("analysis.annotation_status must be unreviewed or reviewed")
    result = {"annotation_status": status}
    for field, vocabulary in (("mechanisms", MECHANISMS), ("constraints", CONSTRAINTS)):
        if field not in value:
            continue
        labels = value[field]
        if (not isinstance(labels, list) or any(not isinstance(x, str) or x not in vocabulary for x in labels)
                or len(set(labels)) != len(labels)):
            raise ValueError(f"analysis.{field} must be unique labels from the {field} vocabulary")
        if field == "mechanisms" and not labels:
            raise ValueError("analysis.mechanisms must be non-empty; omit it for an unknown draft")
        result[field] = list(labels)
    if "dependency_chains" in value:
        chains = value["dependency_chains"]
        if not isinstance(chains, list):
            raise ValueError("analysis.dependency_chains must be a list")
        result["dependency_chains"] = []
        for item in chains:
            if not isinstance(item, dict) or set(item) != {"chain", "evidence"}:
                raise ValueError("each dependency chain must contain only chain and evidence")
            chain, evidence = item["chain"], item["evidence"]
            if (not isinstance(chain, list) or len(chain) < 2
                    or any(not isinstance(x, str) or x not in MECHANISMS for x in chain)
                    or len(set(chain)) < 2):
                raise ValueError("dependency chain must contain at least two different mechanism labels")
            if any(a == b for a, b in zip(chain, chain[1:])):
                raise ValueError("dependency chain cannot repeat adjacent mechanism labels")
            if not set(chain) <= set(result.get("mechanisms", [])):
                raise ValueError("dependency chain labels must belong to analysis.mechanisms")
            if not isinstance(evidence, str) or not evidence.strip():
                raise ValueError("dependency chain evidence must be non-empty text")
            missing = set(re.findall(r"\{([^{}]+)\}", evidence)) - declared
            if missing:
                raise ValueError(f"dependency chain evidence references unknown alias(es): {sorted(missing)}")
            result["dependency_chains"].append({"chain": list(chain), "evidence": evidence})
    if status == "reviewed" and analysis_interaction_type(result) is None:
        raise ValueError("reviewed analysis requires mechanisms, constraints and dependency_chains")
    return result


def analysis_interaction_type(analysis: dict[str, Any] | None) -> str | None:
    """Derive composition only for complete annotations; review status is a separate gate.

    Callers use normalized annotations. Incomplete drafts have unknown, rather
    than independent, use. Never persist this derived value in a map YAML.
    """
    if (not analysis or not analysis.get("mechanisms")
            or "constraints" not in analysis or "dependency_chains" not in analysis):
        return None
    return "dependent_composition" if analysis["dependency_chains"] else "independent_use"


def _normalize_entities(
    raw: Any,
    aliases: dict[str, str],
    entity_classes: dict[str, str],
    entity_indexes: dict[str, int],
    pending_active_when: list[tuple[str, Any, dict[str, Any]]],
) -> list[dict[str, Any]]:
    result = []
    for item_id, item in _iter_named_items(raw):
        if not isinstance(item, dict):
            raise TypeError(f"entity {item_id!r} must be a mapping")
        targetname = str(item.get("targetname") or item_id)
        classname = _required_str(item, "classname", f"entity {item_id!r}")
        aliases[str(item_id)] = targetname
        aliases[targetname] = targetname
        entity_classes[targetname] = classname
        policy = item.get("geometry_policy", geometry_policy(classname, str(item_id)))
        if not isinstance(policy, str) or policy not in GEOMETRY_POLICIES:
            raise ValueError(f"entity {item_id!r} has invalid geometry_policy")
        # "name" keeps the spec alias so plan-text grounding can resolve
        # {alias} placeholders back to this identity at runtime.
        normalized = {"name": str(item_id), "targetname": targetname,
                      "classname": classname, "geometry_policy": policy}
        if "active_when" in item:
            pending_active_when.append(
                (f"entity {item_id!r}", item["active_when"], normalized))
        if "entity_index" in item:
            entity_index = int(item["entity_index"])
            normalized["entity_index"] = entity_index
            entity_indexes[targetname] = entity_index
        result.append(normalized)
    return result


def _normalize_geometry(
    raw: Any,
    aliases: dict[str, str],
    entity_classes: dict[str, str],
    pending_active_when: list[tuple[str, Any, dict[str, Any]]],
) -> list[dict[str, Any]]:
    result = []
    for item_id, item in _iter_named_items(raw):
        if not isinstance(item, dict):
            raise TypeError(f"geometry {item_id!r} must be a mapping")
        targetname = str(item.get("targetname") or item_id)
        geometry_type = str(item.get("type") or item.get("classname") or "")
        classname = _geometry_classname(geometry_type)
        aliases[str(item_id)] = targetname
        aliases[targetname] = targetname
        entity_classes[targetname] = classname

        normalized = {
            "name": str(item_id),
            "targetname": targetname,
            "classname": classname,
            "corner": _vector(item, "corner", f"geometry {item_id!r}"),
            "u_corner": _vector(item, "u_corner", f"geometry {item_id!r}"),
            "v_corner": _vector(item, "v_corner", f"geometry {item_id!r}"),
        }
        if classname == "pbench_volume":
            normalized["w_corner"] = _vector(item, "w_corner", f"geometry {item_id!r}")
        if "thickness" in item:
            normalized["thickness"] = float(item["thickness"])
        if "active_when" in item:
            pending_active_when.append(
                (f"geometry {item_id!r}", item["active_when"], normalized))
        if "debug" in item:
            normalized["debug"] = bool(item["debug"])
        result.append(normalized)
    return result


def _normalize_seen(
    raw: Any,
    aliases: dict[str, str],
    entity_classes: dict[str, str],
    entity_indexes: dict[str, int],
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError("seen must be a list")
    result = []
    for item in raw:
        if isinstance(item, str):
            targetname = _resolve_ref(item, aliases)
            normalized = {
                "id": item,
                "targetname": targetname,
                "classname": entity_classes.get(targetname, ""),
            }
            if targetname in entity_indexes:
                normalized["entity_index"] = entity_indexes[targetname]
            result.append(normalized)
        elif isinstance(item, dict):
            target_ref = item.get("target") or item.get("targetname")
            if target_ref is None:
                raise ValueError(f"seen item missing target/targetname: {item!r}")
            targetname = _resolve_ref(str(target_ref), aliases)
            normalized = {
                "id": str(item.get("id") or targetname),
                "targetname": targetname,
                "classname": str(item.get("classname") or entity_classes.get(targetname, "")),
            }
            if "entity_index" in item:
                normalized["entity_index"] = int(item["entity_index"])
            elif targetname in entity_indexes:
                normalized["entity_index"] = entity_indexes[targetname]
            result.append(normalized)
        else:
            raise TypeError(f"invalid seen item: {item!r}")
    return result


def _normalize_seen_gate(raw: Any, aliases: dict[str, str]) -> dict[str, str] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("seen_gate must be a mapping")
    door = raw.get("door")
    if door is None or str(door) == "":
        raise ValueError(f"seen_gate missing door: {raw!r}")
    predicate = str(raw.get("predicate") or "IsFullyOpen")
    if predicate != "IsFullyOpen":
        raise ValueError(f"unsupported seen_gate predicate: {predicate!r}")
    return {
        "door": _resolve_ref(str(door), aliases),
        "predicate": predicate,
    }


def _normalize_triggers(raw: Any, aliases: dict[str, str]) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError("triggers must be a list")
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise TypeError(f"trigger must be a mapping: {item!r}")
        target = item.get("target") or item.get("targetname")
        if target is None:
            raise ValueError(f"trigger missing target/targetname: {item!r}")
        result.append(
            {
                "targetname": _resolve_ref(str(target), aliases),
                "output": _required_str(item, "output", "trigger"),
            }
        )
    return result


def _normalize_progress(raw: Any, aliases: dict[str, str]) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError("progress must be a list")
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise TypeError(f"progress item must be a mapping: {item!r}")
        if "index" not in item:
            raise ValueError(f"progress item missing index: {item!r}")
        predicate = item.get("predicate", item.get("predicates"))
        if predicate is None:
            raise ValueError(f"progress item missing predicate: {item!r}")
        normalized = {
            "index": item["index"],
            "predicates": _normalize_predicate(predicate, aliases),
        }
        if "id" in item:
            normalized["id"] = item["id"]
        if "instruction" in item:
            normalized["instruction"] = str(item["instruction"])
        if "assumes" in item:
            normalized["assumes"] = _normalize_nullable_predicate(item["assumes"], aliases)
        if "reference_steps" in item:
            normalized["reference_steps"] = _normalize_reference_steps(
                item["reference_steps"],
                aliases,
                f"progress {item['index']!r}",
            )
        result.append(normalized)
    return result


def _normalize_reference_steps(
    raw: Any,
    aliases: dict[str, str],
    context: str,
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError(f"{context} reference_steps must be a list")

    result = []
    for step_index, step in enumerate(raw, start=1):
        if not isinstance(step, dict):
            raise TypeError(
                f"{context} reference_steps item {step_index} must be a mapping: {step!r}"
            )
        if "action" in step:
            raise ValueError(
                f"{context} reference_steps item {step_index} uses unsupported action labels"
            )
        normalized: dict[str, Any] = {}
        if "predicate" in step or "predicates" in step:
            predicate = step.get("predicate", step.get("predicates"))
            normalized["predicates"] = _normalize_nullable_predicate(predicate, aliases)
        result.append(normalized)
    return result


def _normalize_nullable_predicate(raw: Any, aliases: dict[str, str]) -> list[Any] | None:
    if raw is None:
        return None
    return _normalize_predicate(raw, aliases)


def _normalize_active_when(raw: Any, aliases: dict[str, str], context: str) -> list[Any] | bool:
    """Normalize a presence-gate condition: predicate string, or literal bool.

    ``false`` means the entry never enters agent-facing observations; the
    predicate form is resolved with the same alias/ref rules as progress.
    """
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return _normalize_predicate(raw, aliases)
    raise TypeError(
        f"{context} active_when must be a predicate string or boolean: {raw!r}"
    )


def _normalize_predicate(raw: Any, aliases: dict[str, str]) -> list[Any]:
    if isinstance(raw, str):
        raw = parse_predicate_expr(raw)
    if not isinstance(raw, list) or not raw:
        raise TypeError(f"predicate must be a string or non-empty list: {raw!r}")

    head = str(raw[0])
    if head in {"and", "or"}:
        return [head, *[_normalize_predicate(item, aliases) for item in raw[1:]]]
    if head in {"not", "once"}:
        if len(raw) != 2:
            raise ValueError(f"{head} predicate expects one operand: {raw!r}")
        return [head, _normalize_predicate(raw[1], aliases)]
    if head == "handoff":
        if len(raw) != 4:
            raise ValueError(
                f"handoff predicate expects max gap, first, and second operands: {raw!r}"
            )
        max_gap = float(raw[1])
        if not math.isfinite(max_gap) or max_gap < 0:
            raise ValueError(
                f"handoff max gap must be finite and non-negative: {raw!r}"
            )
        return [
            "handoff",
            max_gap,
            _normalize_predicate(raw[2], aliases),
            _normalize_predicate(raw[3], aliases),
        ]
    if head == "for":
        if len(raw) != 3:
            raise ValueError(f"for predicate expects seconds and one operand: {raw!r}")
        seconds = float(raw[1])
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"for predicate seconds must be finite and non-negative: {raw!r}")
        return ["for", seconds, _normalize_predicate(raw[2], aliases)]
    if head == "recent":
        if len(raw) != 3:
            raise ValueError(f"recent predicate expects seconds and one operand: {raw!r}")
        seconds = float(raw[1])
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError(
                f"recent predicate seconds must be finite and non-negative: {raw!r}")
        return ["recent", seconds, _normalize_predicate(raw[2], aliases)]
    if len(raw) < 2:
        raise ValueError(f"device predicate expects target and method: {raw!r}")
    return [_resolve_ref(head, aliases), *[_resolve_ref(str(item), aliases) for item in raw[1:]]]


def _iter_named_items(raw: Any):
    if raw is None:
        return
    if isinstance(raw, dict):
        for item_id, item in raw.items():
            yield str(item_id), item
        return
    if isinstance(raw, list):
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise TypeError(f"list item {index} must be a mapping")
            item_id = str(item.get("id") or item.get("targetname") or index)
            yield item_id, item
        return
    raise TypeError(f"expected mapping or list, got {type(raw).__name__}")


def _geometry_classname(value: str) -> str:
    if value in {"plane", "pbench_plane"}:
        return "pbench_plane"
    if value in {"volume", "pbench_volume"}:
        return "pbench_volume"
    raise ValueError(f"unsupported geometry type/classname: {value!r}")


def _vector(item: dict[str, Any], key: str, context: str) -> list[float]:
    value = item.get(key)
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{context} {key} must be a 3-item list")
    return [float(v) for v in value]


def _required_str(item: dict[str, Any], key: str, context: str) -> str:
    value = item.get(key)
    if value is None or str(value) == "":
        raise ValueError(f"{context} missing required {key}")
    return str(value)


def _resolve_ref(value: str, aliases: dict[str, str]) -> str:
    return aliases.get(value, value)


def _map_id_to_filename(map_id: str) -> str:
    parts = map_id.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"map_id must look like '<workshop>/<map>': {map_id!r}")
    return f"{parts[0]}_{parts[1]}.yaml"
