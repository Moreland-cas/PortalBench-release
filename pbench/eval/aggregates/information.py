"""Pooled object and interaction coverage across independent map-runs."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from pbench.eval.types import RunEvaluation


def summarize_information(runs: Sequence[RunEvaluation]) -> dict[str, Any]:
    """Sum run-local hits and denominators, keeping repeats independent.

    An empty annotated set has no defined coverage rate. Missing or invalid
    counts are excluded explicitly, rather than treated as zero coverage.
    """
    seen = _coverage(runs, "key_entity_seen_count", "key_entity_total")
    trigger = _coverage(runs, "key_entity_trigger_count", "key_trigger_total")
    return {
        "n": len(runs),
        "aggregation": "pooled_coverage_v1",
        "key_entity_seen_rate": seen.pop("rate"),
        "key_entity_seen_count": seen.pop("count"),
        "key_entity_total": seen.pop("total"),
        "key_entity_trigger_rate": trigger.pop("rate"),
        "key_entity_trigger_count": trigger.pop("count"),
        "key_trigger_total": trigger.pop("total"),
        "coverage": {"seen": seen, "trigger": trigger},
    }


def _coverage(runs: Sequence[RunEvaluation], count_key: str, total_key: str) -> dict[str, Any]:
    hits = total = n = empty = missing = invalid = 0
    for run in runs:
        information = run.records.get("information", {})
        count = information.get("metrics", {}).get(count_key)
        denominator = information.get("metadata", {}).get(total_key)
        if count is None or denominator is None:
            missing += 1
        elif not (_is_count(count) and _is_count(denominator) and count <= denominator):
            invalid += 1
        elif denominator == 0:
            empty += 1
        else:
            hits += int(count)
            total += int(denominator)
            n += 1
    return {
        "rate": hits / total if total else None,
        "count": hits,
        "total": total,
        "n": n,
        "empty_runs": empty,
        "missing_runs": missing,
        "invalid_runs": invalid,
        "excluded_runs": empty + missing + invalid,
    }


def _is_count(value: Any) -> bool:
    return (type(value) in (int, float) and math.isfinite(value)
            and value >= 0 and value == int(value))
