from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from pbench.maps.core.predicate_catalog import CLASS_TO_KIND, PREDICATE_ARITY, PREDICATES_BY_KIND

from pbench.maps.core.map_spec import SPEC_DIR, load_map_spec, map_id_to_spec_path
from pbench.maps.core.predicate_expr import parse_predicate_expr


SUPPORTED_SCHEMA_VERSION = 1

TOP_LEVEL_KEYS = {
    "schema_version",
    "map_id",
    "source_map_id",
    "tick_interval",
    "debug",
    "entities",
    "geometry",
    "seen_gate",
    "seen",
    "triggers",
    "finish",
    "progress",
    "plan",
    "plan_english",
    "analysis",
    "static_graph",
}

ENTITY_KEYS = {"targetname", "classname", "entity_index", "geometry_policy", "active_when"}
GEOMETRY_KEYS = {
    "targetname",
    "type",
    "classname",
    "corner",
    "u_corner",
    "v_corner",
    "w_corner",
    "thickness",
    "debug",
    "active_when",
}
SEEN_GATE_KEYS = {"door", "predicate"}
TRIGGER_KEYS = {"target", "targetname", "output"}
PROGRESS_KEYS = {"index", "id", "predicate", "predicates", "instruction", "assumes", "reference_steps"}
REFERENCE_STEP_KEYS = {"predicate", "predicates"}

SUPPORTED_OUTPUTS = {
    "OnPressed",
    "OnUnPressed",
    "OnOpen",
    "OnClose",
    "OnFullyOpen",
    "OnFullyClosed",
    "OnPowered",
    "OnUnpowered",
    "OnButtonReset",
    "OnPlayerPickup",
    "OnPhysGunDrop",
    "OnPainted",
    "OnDissolve",
    "OnFizzleAllPortals",
    "OnDamaged",
    "OnDeploy",
    "OnRetire",
    "OnTipped",
    "OnDeath",
    "OnStartTouch",
    "OnEndTouch",
    "OnStartTouchPortal",
    "OnEndTouchPortal",
    "OnCatapulted",
    "OnFizzled",
    "OnOutOfWorld",
    "OnPlayerPass",
}


# Reserved predicate target for referencing progress milestone state, e.g.
# active_when: "(progress, IsDone, solved)". The argument must be a key the
# VScript runtime registers (id when present, else index).
PROGRESS_REF_TARGET = "progress"

OUTPUTS_BY_KIND = {
    "Button": {"OnPressed", "OnUnPressed", "OnButtonReset"},
    "Pedestal": {"OnPressed", "OnUnPressed", "OnButtonReset"},
    "Door": {"OnOpen", "OnClose", "OnFullyOpen", "OnFullyClosed", "OnPlayerPass"},
    "Cube": {
        "OnPlayerPickup",
        "OnPhysGunDrop",
        "OnFizzled",
        "OnOutOfWorld",
        "OnPainted",
        "OnPowered",
        "OnUnpowered",
    },
    "MonsterBox": {"OnPlayerPickup", "OnPhysGunDrop", "OnFizzled", "OnOutOfWorld"},
    "Laser": {"OnPowered", "OnUnpowered"},
    "Fizzler": {"OnDissolve", "OnFizzleAllPortals", "OnStartTouch", "OnEndTouch"},
    "FaithPlate": {"OnCatapulted"},
    "Turret": {
        "OnPhysGunDrop",
        "OnPainted",
        "OnDamaged",
        "OnDeploy",
        "OnRetire",
        "OnTipped",
        "OnDeath",
    },
    "Plane": {"OnStartTouchPortal", "OnEndTouchPortal"},
}


PLACEHOLDER_RE = re.compile(r"(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})")


@dataclass(frozen=True)
class Issue:
    severity: str
    path: str
    message: str


class DuplicateKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: DuplicateKeyLoader, node: yaml.MappingNode, deep: bool = False):
    seen = set()
    for key_node, _value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


DuplicateKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


class MapSpecValidator:
    def __init__(self, path: Path):
        self.path = path
        self.issues: list[Issue] = []
        self.aliases: set[str] = set()
        self.alias_to_target: dict[str, str] = {}
        self.alias_to_kind: dict[str, str] = {}
        self.alias_to_classname: dict[str, str] = {}
        # active_when may reference objects declared later in the YAML, so the
        # fields are collected with the entities and validated afterwards.
        self.active_when_fields: list[tuple[str, Any]] = []
        # Milestone keys (id when present, else index) that (progress, IsDone,
        # ...) references may target; collected before active_when validation.
        self.progress_ids: set[str] = set()
        self.progress_positions: dict[str, int] = {}

    def validate(self) -> list[Issue]:
        try:
            raw = self._load_yaml()
        except Exception as exc:
            self._error("$", f"cannot load YAML: {exc}")
            return self.issues

        if not isinstance(raw, dict):
            self._error("$", "YAML root must be a mapping")
            return self.issues

        self._validate_top_level(raw)
        self._collect_declared_objects(raw)
        self._collect_progress_refs(raw.get("progress", []))
        self._validate_active_when_fields()
        self._validate_seen_gate(raw.get("seen_gate"))
        self._validate_seen(raw.get("seen", []))
        self._validate_triggers(raw.get("triggers", []))
        self._validate_geometry_seen_and_triggers(raw)
        self._validate_progress(raw.get("progress", []))
        self._validate_normalize(raw)
        return self.issues

    def _load_yaml(self) -> Any:
        with self.path.open("r", encoding="utf-8") as f:
            return yaml.load(f, Loader=DuplicateKeyLoader)

    def _validate_top_level(self, raw: dict[str, Any]) -> None:
        for key in raw:
            if key not in TOP_LEVEL_KEYS:
                self._warn(str(key), "unknown top-level key")

        schema_version = raw.get("schema_version")
        if schema_version != SUPPORTED_SCHEMA_VERSION:
            self._error(
                "schema_version",
                f"must be {SUPPORTED_SCHEMA_VERSION}, got {schema_version!r}",
            )

        map_id = raw.get("map_id")
        if not isinstance(map_id, str) or not self._valid_map_id(map_id):
            self._error("map_id", "must be a string formatted as '<workshop>/<map>'")
        elif self.path.parent == SPEC_DIR:
            expected = f"{map_id.replace('/', '_')}.yaml"
            if self.path.name != expected:
                self._error("map_id", f"does not match filename; expected {expected!r}")

        if "tick_interval" in raw:
            self._validate_positive_number(raw["tick_interval"], "tick_interval")

        for section in ("entities", "geometry"):
            if section in raw and not isinstance(raw[section], (dict, list)):
                self._error(section, "must be a mapping or list")

        if "finish" in raw:
            self._warn("finish", "finish is documented but current runtime scoring uses progress")

        for field in ("plan", "plan_english"):
            if field in raw and not isinstance(raw[field], str):
                self._error(field, f"{field} must be a text block (string)")

    def _collect_declared_objects(self, raw: dict[str, Any]) -> None:
        self._collect_entities(raw.get("entities", {}))
        self._collect_geometry(raw.get("geometry", {}))
        for field in ("plan", "plan_english"):
            self._validate_plan_placeholders(raw.get(field), field)

    def _validate_plan_placeholders(self, plan: Any, field: str = "plan") -> None:
        """Every {name} in the plan text must name a declared object.

        The runtime plan channel grounds each placeholder to that object's
        persistent ID, so a typo here would be a startup failure later.
        """
        if not isinstance(plan, str):
            return
        known = self.aliases | set(self.alias_to_target.values())
        for name in re.findall(r"\{([^{}]+)\}", plan):
            if name not in known:
                self._error(
                    field,
                    f"placeholder {{{name}}} is not a declared entity or "
                    "geometry alias",
                )

    def _collect_entities(self, raw: Any) -> None:
        for alias, item, path in self._iter_named_items(raw, "entities"):
            if not isinstance(item, dict):
                self._error(path, "entity must be a mapping")
                continue
            self._check_unknown_keys(item, ENTITY_KEYS, path)
            classname = item.get("classname")
            targetname = item.get("targetname") or alias
            if not self._validate_alias(alias, path):
                continue
            if not isinstance(targetname, str) or not targetname:
                self._error(f"{path}.targetname", "must be a non-empty string")
            if not isinstance(classname, str) or not classname:
                self._error(f"{path}.classname", "must be a non-empty string")
                continue
            if "entity_index" in item:
                self._validate_entity_index(
                    item["entity_index"], f"{path}.entity_index"
                )

            if "geometry_policy" in item and item["geometry_policy"] not in ("static", "moving", "volatile"):
                self._error(f"{path}.geometry_policy", "must be static, moving, or volatile")
            if "active_when" in item:
                self.active_when_fields.append((f"{path}.active_when", item["active_when"]))
            kind = CLASS_TO_KIND.get(classname)
            if kind is None:
                self._warn(f"{path}.classname", f"unknown classname {classname!r}")
                kind = "Unknown"
            self._register_alias(alias, targetname, classname, kind, path)

    def _collect_geometry(self, raw: Any) -> None:
        for alias, item, path in self._iter_named_items(raw, "geometry"):
            if not isinstance(item, dict):
                self._error(path, "geometry item must be a mapping")
                continue
            self._check_unknown_keys(item, GEOMETRY_KEYS, path)
            if not self._validate_alias(alias, path):
                continue
            geometry_type = item.get("type") or item.get("classname")
            if geometry_type in ("plane", "pbench_plane"):
                classname = "pbench_plane"
                required = ("corner", "u_corner", "v_corner")
                forbidden = ()
            elif geometry_type in ("volume", "pbench_volume"):
                classname = "pbench_volume"
                required = ("corner", "u_corner", "v_corner", "w_corner")
                forbidden = ()
            else:
                self._error(f"{path}.type", f"unsupported geometry type/classname {geometry_type!r}")
                continue

            points: dict[str, list[float]] = {}
            for key in required:
                vec = self._validate_vector(item.get(key), f"{path}.{key}")
                if vec is not None:
                    points[key] = vec
            for key in forbidden:
                if key in item:
                    self._warn(f"{path}.{key}", "field is ignored for this geometry type")
            if "thickness" in item:
                self._validate_positive_number(item["thickness"], f"{path}.thickness")
            if "active_when" in item:
                self.active_when_fields.append((f"{path}.active_when", item["active_when"]))
            self._validate_geometry_shape(points, classname, path)

            targetname = item.get("targetname") or alias
            if not isinstance(targetname, str) or not targetname:
                self._error(f"{path}.targetname", "must be a non-empty string")
                continue
            self._register_alias(alias, targetname, classname, CLASS_TO_KIND[classname], path)

    def _validate_seen_gate(self, raw: Any) -> None:
        if raw is None:
            return
        if not isinstance(raw, dict):
            self._error("seen_gate", "must be a mapping")
            return
        self._check_unknown_keys(raw, SEEN_GATE_KEYS, "seen_gate")
        door = raw.get("door")
        if not self._check_ref(door, "seen_gate.door"):
            return
        if self.alias_to_kind.get(str(door)) != "Door":
            self._error("seen_gate.door", f"{door!r} must refer to a Door entity")
        predicate = raw.get("predicate", "IsFullyOpen")
        if predicate != "IsFullyOpen":
            self._error("seen_gate.predicate", "only IsFullyOpen is supported")

    def _validate_seen(self, raw: Any) -> None:
        if raw is None:
            return
        if not isinstance(raw, list):
            self._error("seen", "must be a list")
            return
        seen_refs: set[str] = set()
        for index, item in enumerate(raw):
            path = f"seen[{index}]"
            if isinstance(item, str):
                ref = item
            elif isinstance(item, dict):
                ref = item.get("target") or item.get("targetname")
                if ref is None:
                    self._error(path, "seen item must contain target or targetname")
                    continue
            else:
                self._error(path, "seen item must be a string or mapping")
                continue
            if self._check_ref(ref, path):
                if str(ref) in seen_refs:
                    self._warn(path, f"duplicate seen reference {ref!r}")
                seen_refs.add(str(ref))

    def _validate_triggers(self, raw: Any) -> None:
        if raw is None:
            return
        if not isinstance(raw, list):
            self._error("triggers", "must be a list")
            return
        seen: set[tuple[str, str]] = set()
        for index, item in enumerate(raw):
            path = f"triggers[{index}]"
            if not isinstance(item, dict):
                self._error(path, "trigger must be a mapping")
                continue
            self._check_unknown_keys(item, TRIGGER_KEYS, path)
            target = item.get("target") or item.get("targetname")
            output = item.get("output")
            if not self._check_ref(target, f"{path}.target"):
                continue
            if not isinstance(output, str) or not output:
                self._error(f"{path}.output", "must be a non-empty string")
                continue
            if output not in SUPPORTED_OUTPUTS:
                self._error(f"{path}.output", f"unsupported output {output!r}")
            kind = self.alias_to_kind.get(str(target), "Unknown")
            allowed = OUTPUTS_BY_KIND.get(kind)
            if allowed is not None and output not in allowed:
                self._warn(
                    f"{path}.output",
                    f"{output!r} is unusual for {kind}; expected one of {sorted(allowed)}",
                )
            key = (str(target), output)
            if key in seen:
                self._warn(path, f"duplicate trigger {target!r}/{output!r}")
            seen.add(key)

    def _validate_geometry_seen_and_triggers(self, raw: dict[str, Any]) -> None:
        """Validate coverage restrictions for predicate-only geometry.

        Planes may be retained for recovery or alternative routes without
        including them in the explicit seen/trigger coverage sets.
        Volumes are predicate-only regions:
        they must not be placed in ``seen`` and do not get an automatic trigger.
        """
        seen_refs: set[str] = set()
        seen_raw = raw.get("seen", [])
        if isinstance(seen_raw, list):
            for item in seen_raw:
                if isinstance(item, str):
                    seen_refs.add(item)
                elif isinstance(item, dict):
                    ref = item.get("target") or item.get("targetname")
                    if isinstance(ref, str):
                        seen_refs.add(ref)

        trigger_pairs: set[tuple[str, str]] = set()
        triggers_raw = raw.get("triggers", [])
        if isinstance(triggers_raw, list):
            for item in triggers_raw:
                if not isinstance(item, dict):
                    continue
                target = item.get("target") or item.get("targetname")
                output = item.get("output")
                if isinstance(target, str) and isinstance(output, str):
                    trigger_pairs.add((target, output))

        for alias, kind in self.alias_to_kind.items():
            if kind == "Volume":
                if alias in seen_refs:
                    self._error(
                        "seen",
                        f"volume geometry {alias!r} must not be included in seen",
                    )
                volume_triggers = [
                    output for target, output in trigger_pairs if target == alias
                ]
                if volume_triggers:
                    self._error(
                        "triggers",
                        f"volume geometry {alias!r} must not define triggers",
                    )

    def _validate_progress(self, raw: Any) -> None:
        if raw is None:
            self._warn("progress", "missing progress list")
            return
        if not isinstance(raw, list):
            self._error("progress", "must be a list")
            return
        if not raw:
            self._warn("progress", "progress list is empty")
            return

        expected_index = 1
        seen_indices: set[Any] = set()
        for index, item in enumerate(raw):
            path = f"progress[{index}]"
            if not isinstance(item, dict):
                self._error(path, "progress item must be a mapping")
                continue
            self._check_unknown_keys(item, PROGRESS_KEYS, path)
            progress_index = item.get("index")
            if not isinstance(progress_index, int):
                self._error(f"{path}.index", "must be an integer")
            else:
                if progress_index in seen_indices:
                    self._error(f"{path}.index", f"duplicate index {progress_index}")
                if progress_index != expected_index:
                    self._error(f"{path}.index", f"must be {expected_index} in list order")
                expected_index += 1
                seen_indices.add(progress_index)

            predicate = item.get("predicate", item.get("predicates"))
            if predicate is None:
                self._error(f"{path}.predicate", "missing predicate")
            else:
                self._validate_predicate(
                    predicate, f"{path}.predicate", progress_position=index,
                )

            if "assumes" in item:
                self._validate_predicate(item["assumes"], f"{path}.assumes", nullable=True)
            if "instruction" in item:
                if not isinstance(item["instruction"], str) or not item["instruction"]:
                    self._error(f"{path}.instruction", "must be a non-empty string")
                else:
                    self._validate_instruction(item["instruction"], f"{path}.instruction")
            self._validate_reference_steps(item.get("reference_steps"), f"{path}.reference_steps")

        first_predicate = raw[0].get("predicate") if isinstance(raw[0], dict) else None
        last_predicate = raw[-1].get("predicate") if isinstance(raw[-1], dict) else None
        if first_predicate is not None and not self._contains_call(first_predicate, "entrance_door", "HasPlayerPassed"):
            self._warn("progress[0].predicate", "first progress is usually entrance_door HasPlayerPassed")
        if last_predicate is not None and not self._contains_call(last_predicate, "exit_door", "HasPlayerPassed"):
            self._warn("progress[-1].predicate", "last progress is usually exit_door HasPlayerPassed")

    def _validate_reference_steps(self, raw: Any, path: str) -> None:
        if raw is None:
            return
        if not isinstance(raw, list):
            self._error(path, "must be a list")
            return
        if not raw:
            self._warn(path, "reference_steps is empty")
        for index, step in enumerate(raw):
            step_path = f"{path}[{index}]"
            if not isinstance(step, dict):
                self._error(step_path, "reference step must be a mapping")
                continue
            self._check_unknown_keys(step, REFERENCE_STEP_KEYS, step_path)
            if "action" in step:
                self._error(
                    f"{step_path}.action",
                    "action labels are not supported without minimal-action ground truth",
                )
            predicate = step.get("predicate", step.get("predicates"))
            if predicate is not None:
                self._validate_predicate(predicate, f"{step_path}.predicate", nullable=True)
            else:
                self._warn(f"{step_path}.predicate", "missing predicate")

    def _validate_active_when_fields(self) -> None:
        for path, raw in self.active_when_fields:
            self._validate_active_when(raw, path)

    def _collect_progress_refs(self, raw: Any) -> None:
        # Mirror Progress.RegisterSpec keys: id when present, else index.
        if not isinstance(raw, list):
            return
        for position, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            key = item.get("id", item.get("index"))
            if key is not None:
                self.progress_ids.add(str(key))
                self.progress_positions[str(key)] = position

    def _validate_active_when(self, raw: Any, path: str) -> None:
        if raw is None:
            return
        if isinstance(raw, bool):
            if raw:
                self._warn(path, "active_when: true is the default and can be omitted")
            return
        if not isinstance(raw, str):
            self._error(path, "must be a predicate string or boolean")
            return
        self._validate_predicate(raw, path)

    def _validate_progress_ref(self, predicate: Any, args: list[Any], path: str) -> None:
        """Validate a (progress, IsDone, <index/id>) reference.

        The referenced key must be one the VScript runtime registers; an
        unknown key would evaluate false forever and silently hide the gated
        instance, breaking the fail-open contract.
        """
        if not isinstance(predicate, str) or predicate != "IsDone":
            self._error(
                f"{path}.predicate",
                f"progress references only support 'IsDone', got {predicate!r}",
            )
            return
        if len(args) != 1 or not isinstance(args[0], str):
            self._error(
                f"{path}.args",
                "'IsDone' expects exactly one progress index/id argument",
            )
            return
        if args[0] not in self.progress_ids:
            known = ", ".join(sorted(self.progress_ids)) or "none declared"
            self._error(
                f"{path}.args[0]",
                f"unknown progress index/id {args[0]!r}; declared: {known}",
            )

    def _validate_predicate(
        self, raw: Any, path: str, *, nullable: bool = False,
        progress_position: int | None = None,
    ) -> None:
        if raw is None and nullable:
            return
        try:
            expr = parse_predicate_expr(raw) if isinstance(raw, str) else raw
        except Exception as exc:
            self._error(path, f"invalid predicate syntax: {exc}")
            return
        if not isinstance(expr, list) or not expr:
            self._error(path, "predicate must be a string or non-empty list")
            return
        self._validate_predicate_expr(expr, path, allow_handoff=True)
        if progress_position is not None:
            self._validate_progress_dependencies(expr, path, progress_position)

    def _validate_progress_dependencies(self, expr: Any, path: str, position: int) -> None:
        """Only earlier milestones may be dependencies of a checkpoint."""
        if not isinstance(expr, list) or not expr:
            return
        if (len(expr) == 3 and expr[:2] == [PROGRESS_REF_TARGET, "IsDone"]
                and isinstance(expr[2], str)):
            target_position = self.progress_positions.get(expr[2])
            if target_position is not None and target_position >= position:
                self._error(
                    path, "progress predicates may only reference earlier milestones "
                    f"(self/forward reference to {expr[2]!r})",
                )
            return
        for index, child in enumerate(expr[1:], 1):
            if isinstance(child, list):
                self._validate_progress_dependencies(child, f"{path}[{index}]", position)

    def _validate_predicate_expr(
        self,
        expr: Any,
        path: str,
        *,
        allow_handoff: bool = False,
        allow_for: bool = True,
    ) -> None:
        if not isinstance(expr, list) or not expr:
            self._error(path, "predicate expression must be a non-empty list")
            return
        head = expr[0]
        if head in ("and", "or"):
            if len(expr) < 3:
                self._error(path, f"{head!r} predicate should have at least two operands")
            for index, child in enumerate(expr[1:], start=1):
                self._validate_predicate_expr(
                    child,
                    f"{path}.{head}[{index}]",
                    allow_for=allow_for,
                )
            return
        if head in ("not", "once"):
            if len(expr) != 2:
                self._error(path, f"{head!r} predicate expects one operand")
                return
            self._validate_predicate_expr(
                expr[1],
                f"{path}.{head}",
                allow_for=allow_for,
            )
            return
        if head == "handoff":
            if not allow_handoff:
                self._error(path, "'handoff' must be the outermost predicate operator")
                return
            if len(expr) != 4:
                self._error(path, "'handoff' expects max gap, first, and second operands")
                return
            try:
                max_gap = float(expr[1])
            except (TypeError, ValueError):
                self._error(f"{path}.max_gap", "'handoff' max gap must be a number")
                return
            if not math.isfinite(max_gap) or max_gap < 0:
                self._error(
                    f"{path}.max_gap",
                    "'handoff' max gap must be a finite non-negative number",
                )
            self._validate_handoff_stage(expr[2], f"{path}.handoff.first")
            self._validate_handoff_stage(expr[3], f"{path}.handoff.second")
            return
        if head == "after":
            self._error(path, "'after' was removed; use '(A handoff B, seconds)'")
            return
        if head == "for":
            if not allow_for:
                self._error(path, "nested 'for' is not supported inside a handoff stage")
                return
            if len(expr) != 3:
                self._error(path, "'for' predicate expects seconds and one operand")
                return
            try:
                seconds = float(expr[1])
            except (TypeError, ValueError):
                self._error(f"{path}.seconds", "'for' seconds must be a number")
                return
            if not math.isfinite(seconds) or seconds < 0:
                self._error(f"{path}.seconds", "'for' seconds must be a finite non-negative number")
                return
            self._validate_predicate_expr(expr[2], f"{path}.for")
            return
        if head == "recent":
            if not allow_for:
                self._error(path, "nested 'recent' is not supported inside a handoff stage")
                return
            if len(expr) != 3:
                self._error(path, "'recent' predicate expects seconds and one operand")
                return
            try:
                seconds = float(expr[1])
            except (TypeError, ValueError):
                self._error(f"{path}.seconds", "'recent' seconds must be a number")
                return
            if not math.isfinite(seconds) or seconds < 0:
                self._error(f"{path}.seconds", "'recent' seconds must be a finite non-negative number")
                return
            self._validate_predicate_expr(expr[2], f"{path}.recent")
            return
        if len(expr) < 2:
            self._error(path, "device predicate must contain target and predicate name")
            return

        target = expr[0]
        predicate = expr[1]
        args = expr[2:]
        if target == PROGRESS_REF_TARGET:
            self._validate_progress_ref(predicate, args, path)
            return
        if not isinstance(target, str) or not self._check_ref(target, f"{path}.target"):
            return
        if not isinstance(predicate, str) or not predicate:
            self._error(f"{path}.predicate", "predicate name must be a non-empty string")
            return

        kind = self.alias_to_kind.get(target, "Unknown")
        allowed = PREDICATES_BY_KIND.get(kind)
        if allowed is not None and predicate not in allowed:
            self._error(
                f"{path}.predicate",
                f"{predicate!r} is not supported for {kind}; expected one of {sorted(allowed)}",
            )
        elif allowed is None:
            self._warn(f"{path}.target", f"cannot check predicates for unknown classname")

        min_args, max_args = PREDICATE_ARITY.get(predicate, (0, 0))
        if not (min_args <= len(args) <= max_args):
            expected = str(min_args) if min_args == max_args else f"{min_args}-{max_args}"
            self._error(f"{path}.args", f"{predicate!r} expects {expected} extra args, got {len(args)}")

        for arg_index, arg in enumerate(args):
            if isinstance(arg, str):
                self._check_ref(arg, f"{path}.args[{arg_index}]")
            else:
                self._error(f"{path}.args[{arg_index}]", "predicate args must be strings")

        if predicate == "IsOnButton" and len(args) == 1:
            arg_kind = self.alias_to_kind.get(str(args[0]))
            if arg_kind not in {"Button", "Pedestal"}:
                self._error(f"{path}.args[0]", "IsOnButton arg must refer to a button")
        if predicate == "EntityOn" and target in self.alias_to_kind:
            self._warn(path, "EntityOn is documented as (entity, EntityOn, plane); verify argument order")

    def _validate_handoff_stage(self, expr: Any, path: str) -> None:
        if isinstance(expr, list) and expr and expr[0] == "for":
            if len(expr) != 3:
                self._error(path, "handoff stage 'for' expects seconds and one operand")
                return
            try:
                seconds = float(expr[1])
            except (TypeError, ValueError):
                self._error(f"{path}.seconds", "handoff stage duration must be a number")
                return
            if not math.isfinite(seconds) or seconds < 0:
                self._error(
                    f"{path}.seconds",
                    "handoff stage duration must be a finite non-negative number",
                )
            self._validate_predicate_expr(
                expr[2],
                f"{path}.condition",
                allow_for=False,
            )
            return
        self._validate_predicate_expr(expr, path, allow_for=False)

    def _validate_instruction(self, instruction: str, path: str) -> None:
        for placeholder in PLACEHOLDER_RE.findall(instruction):
            self._check_ref(placeholder, f"{path}.{{{placeholder}}}")

    def _validate_normalize(self, raw: dict[str, Any]) -> None:
        map_id = raw.get("map_id")
        if not isinstance(map_id, str) or not self._valid_map_id(map_id):
            return
        try:
            load_map_spec(map_id, path=self.path)
        except Exception as exc:
            self._error("$", f"normalize_map_spec failed: {exc}")

    def _contains_call(self, raw: Any, target: str, predicate: str) -> bool:
        try:
            expr = parse_predicate_expr(raw) if isinstance(raw, str) else raw
        except Exception:
            return False
        return self._expr_contains_call(expr, target, predicate)

    def _expr_contains_call(self, expr: Any, target: str, predicate: str) -> bool:
        if not isinstance(expr, list) or not expr:
            return False
        if expr[0] in ("and", "or"):
            return any(self._expr_contains_call(child, target, predicate) for child in expr[1:])
        if expr[0] in ("not", "once"):
            return len(expr) == 2 and self._expr_contains_call(expr[1], target, predicate)
        if expr[0] == "handoff":
            return (
                len(expr) == 4
                and (
                    self._expr_contains_call(expr[2], target, predicate)
                    or self._expr_contains_call(expr[3], target, predicate)
                )
            )
        if expr[0] == "for":
            return len(expr) == 3 and self._expr_contains_call(expr[2], target, predicate)
        if expr[0] == "recent":
            return len(expr) == 3 and self._expr_contains_call(expr[2], target, predicate)
        return len(expr) >= 2 and expr[0] == target and expr[1] == predicate

    def _iter_named_items(self, raw: Any, section: str):
        if raw is None:
            return
        if isinstance(raw, dict):
            for alias, item in raw.items():
                yield str(alias), item, f"{section}.{alias}"
            return
        if isinstance(raw, list):
            for index, item in enumerate(raw):
                if isinstance(item, dict):
                    alias = str(item.get("id") or item.get("targetname") or index)
                else:
                    alias = str(index)
                yield alias, item, f"{section}[{index}]"
            return
        self._error(section, "must be a mapping or list")

    def _register_alias(
        self,
        alias: str,
        targetname: str,
        classname: str,
        kind: str,
        path: str,
    ) -> None:
        if alias in self.aliases:
            self._error(path, f"duplicate alias {alias!r}")
            return
        if alias == PROGRESS_REF_TARGET:
            self._error(
                path,
                f"{alias!r} is reserved for (progress, IsDone, ...) references",
            )
            return
        self.aliases.add(alias)
        self.alias_to_target[alias] = targetname
        self.alias_to_kind[alias] = kind
        self.alias_to_classname[alias] = classname
        if targetname in self.alias_to_target and targetname != alias:
            self._warn(path, f"targetname {targetname!r} is also used as an alias/reference")

    def _validate_alias(self, alias: str, path: str) -> bool:
        if not alias or not isinstance(alias, str):
            self._error(path, "alias must be a non-empty string")
            return False
        if re.search(r"\s", alias):
            self._error(path, f"alias {alias!r} must not contain whitespace")
            return False
        return True

    def _check_ref(self, value: Any, path: str) -> bool:
        if not isinstance(value, str) or not value:
            self._error(path, "must be a non-empty string reference")
            return False
        if value in self.aliases:
            return True
        known = ", ".join(sorted(self.aliases))
        self._error(path, f"unknown reference {value!r}; known aliases: {known}")
        return False

    def _validate_vector(self, value: Any, path: str) -> list[float] | None:
        if not isinstance(value, list) or len(value) != 3:
            self._error(path, "must be a 3-item list")
            return None
        result = []
        for index, item in enumerate(value):
            if not isinstance(item, (int, float)) or not math.isfinite(float(item)):
                self._error(f"{path}[{index}]", "must be a finite number")
                return None
            result.append(float(item))
        return result

    def _validate_geometry_shape(self, points: dict[str, list[float]], classname: str, path: str) -> None:
        corner = points.get("corner")
        u_corner = points.get("u_corner")
        v_corner = points.get("v_corner")
        if corner is None or u_corner is None or v_corner is None:
            return
        u = _sub(u_corner, corner)
        v = _sub(v_corner, corner)
        if _norm(u) <= 1e-6:
            self._error(f"{path}.u_corner", "must differ from corner")
        if _norm(v) <= 1e-6:
            self._error(f"{path}.v_corner", "must differ from corner")
        if _norm(_cross(u, v)) <= 1e-6:
            self._error(path, "corner/u_corner/v_corner are degenerate or collinear")
        if classname == "pbench_volume":
            w_corner = points.get("w_corner")
            if w_corner is None:
                return
            w = _sub(w_corner, corner)
            if _norm(w) <= 1e-6:
                self._error(f"{path}.w_corner", "must differ from corner")
            if abs(_dot(_cross(u, v), w)) <= 1e-6:
                self._error(path, "volume corners are degenerate or coplanar")

    def _validate_positive_number(self, value: Any, path: str) -> None:
        if not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
            self._error(path, "must be a positive finite number")

    def _validate_entity_index(self, value: Any, path: str) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            self._error(path, "must be a non-negative integer")

    def _check_unknown_keys(self, item: dict[str, Any], allowed: set[str], path: str) -> None:
        for key in item:
            if key not in allowed:
                self._warn(f"{path}.{key}", "unknown key")

    def _valid_map_id(self, value: str) -> bool:
        parts = value.split("/")
        return len(parts) == 2 and all(parts)

    def _error(self, path: str, message: str) -> None:
        self.issues.append(Issue("ERROR", path, message))

    def _warn(self, path: str, message: str) -> None:
        self.issues.append(Issue("WARN", path, message))


def validate_file(path: Path) -> list[Issue]:
    return MapSpecValidator(path).validate()


def _sub(a: list[float], b: list[float]) -> list[float]:
    return [a[i] - b[i] for i in range(3)]


def _dot(a: list[float], b: list[float]) -> float:
    return sum(a[i] * b[i] for i in range(3))


def _cross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _norm(a: list[float]) -> float:
    return math.sqrt(_dot(a, a))


def _path_for_arg(value: str) -> Path:
    candidate = Path(value)
    if candidate.exists():
        return candidate
    return map_id_to_spec_path(value)


def _format_issue(path: Path, issue: Issue) -> str:
    return f"{path}: {issue.severity}: {issue.path}: {issue.message}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate PBench map spec YAML files.")
    parser.add_argument("specs", nargs="*", help="YAML path or map id '<workshop>/<map>'.")
    parser.add_argument("--all", action="store_true", help="Validate all YAML files under pbench/maps/specs.")
    parser.add_argument(
        "--include-templates",
        action="store_true",
        help="Include template/example YAML files when used with --all.",
    )
    parser.add_argument("--warnings-as-errors", action="store_true", help="Return non-zero on warnings.")
    args = parser.parse_args(argv)

    if args.all:
        paths = sorted(SPEC_DIR.glob("*.yaml"))
        if not args.include_templates:
            paths = [path for path in paths if path.name not in {"template.yaml"}]
    else:
        paths = [_path_for_arg(value) for value in args.specs]

    if not paths:
        parser.error("provide one or more specs, or use --all")

    has_error = False
    has_warning = False
    for path in paths:
        if not path.is_absolute():
            path = path.resolve()
        issues = validate_file(path)
        errors = [issue for issue in issues if issue.severity == "ERROR"]
        warnings = [issue for issue in issues if issue.severity == "WARN"]
        has_error = has_error or bool(errors)
        has_warning = has_warning or bool(warnings)
        if issues:
            for issue in issues:
                print(_format_issue(path, issue))
        else:
            print(f"{path}: OK")

    if has_error or (args.warnings_as_errors and has_warning):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
