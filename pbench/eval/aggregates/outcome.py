from __future__ import annotations

"""Cross-run aggregation for terminal run state (``run_end``)."""

from collections import Counter
from collections.abc import Sequence
from typing import Any

from pbench.eval.runlog import RunLog


def summarize_outcome(logs: Sequence[RunLog]) -> dict[str, Any]:
    """Count run endings and agent-error causes across a suite.

    Runs that ended in ``agent_error`` still contribute their partial
    progress to every other aggregate; this block is what tells the reader
    how much weight those numbers carry.
    """

    status_counts = Counter(log.status for log in logs if log.status)
    error_phases = Counter(
        log.error_phase for log in logs if log.status == 'agent_error' and log.error_phase)
    error_types = Counter(
        log.error_type for log in logs if log.status == 'agent_error' and log.error_type)
    decisions = [float(log.decisions) for log in logs if log.decisions]
    return {
        "n": len(logs),
        "status_counts": dict(sorted(status_counts.items())),
        "status_rate": {
            status: count / len(logs)
            for status, count in sorted(status_counts.items())
        },
        "agent_error_phases": dict(sorted(error_phases.items())),
        "agent_error_types": dict(sorted(error_types.items())),
        "model_service_error_categories": dict(sorted(Counter(
            log.error_category or 'unknown' for log in logs
            if log.status == 'model_service_error').items())),
        "median_decisions": _median(decisions),
    }


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2
