"""Derive benchmark milestones from canonical runtime events."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


class TriggerMatcher:
    """Match raw world events against the frozen map's explicit trigger spec."""

    def __init__(self, map_spec: Mapping[str, Any] | None):
        specs = () if map_spec is None else map_spec.get("triggers", ())
        self._wanted = frozenset(
            (str(item["targetname"]), str(item["output"]))
            for item in specs
            if isinstance(item, Mapping)
            and item.get("targetname")
            and item.get("output")
        )

    def match(
        self,
        event: Mapping[str, Any],
        *,
        completed: Iterable[tuple[str, str]] = (),
    ) -> tuple[dict[str, Any], ...]:
        if event.get("event_type") != "event":
            return ()

        candidates: list[tuple[str, str]] = []
        targetname = event.get("trigger_entity")
        output = event.get("trigger_function")
        if targetname and output:
            candidates.append((str(targetname), str(output)))

        if output == "OnPlacedSuccessfully":
            relations = event.get("private_relations")
            if isinstance(relations, Mapping):
                for plane in relations.get("placed_on_planes", ()):
                    plane_name = self._relation_targetname(plane)
                    if plane_name:
                        candidates.append((plane_name, "OnStartTouchPortal"))

        done = set(completed)
        result = []
        for key in dict.fromkeys(candidates):
            if key not in self._wanted or key in done:
                continue
            done.add(key)
            targetname, trigger_function = key
            derived = {
                "event_type": "trigger",
                "trigger_entity": targetname,
                "trigger_function": trigger_function,
                "derived_from": "event",
            }
            for field in (
                "life_time",
                "game_time",
                "wall_elapsed_at_receive",
                "agent_time_before_event",
            ):
                if field in event:
                    derived[field] = event[field]
            result.append(derived)
        return tuple(result)

    @staticmethod
    def _relation_targetname(relation: Any) -> str:
        if isinstance(relation, str):
            return relation
        if isinstance(relation, Mapping):
            value = relation.get("targetname")
            return "" if value is None else str(value)
        return ""


__all__ = ["TriggerMatcher"]
