"""Scoring policy, independent of raw monitor IDs and execution provenance."""
from __future__ import annotations
import re
from typing import Any

PROGRESS_SEMANTICS = "puzzle_checkpoint_prefix_v2"


def is_entrance_pass(step: dict[str, Any]) -> bool:
    """Exclude only the atomic entrance passage, never an arbitrary first node."""
    predicate = step.get("predicates", step.get("predicate"))
    if isinstance(predicate, str):
        return bool(re.fullmatch(r"\(\s*@?entrance_door\s*,\s*HasPlayerPassed\s*\)", predicate))
    return (isinstance(predicate, (list, tuple)) and len(predicate) == 2
            and predicate[0] in ("@entrance_door", "entrance_door")
            and predicate[1] == "HasPlayerPassed")


def _steps(map_spec: dict[str, Any] | None) -> list[dict[str, Any]]:
    progress = (map_spec or {}).get("progress")
    return [step for step in progress if isinstance(step, dict)] if isinstance(progress, list) else []


def scored_progress(map_spec: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return puzzle milestones; keep admission telemetry in the source spec."""
    return [step for step in _steps(map_spec)
            if not is_entrance_pass(step)]


def admission_progress_ids(map_spec: dict[str, Any] | None) -> set[str]:
    return {str(step[key]) for step in _steps(map_spec)
            if is_entrance_pass(step)
            for key in ("id", "index") if step.get(key) is not None}
