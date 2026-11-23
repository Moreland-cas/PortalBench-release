from __future__ import annotations

"""Cross-run aggregation for effort metrics."""

from collections.abc import Sequence
from typing import Any

from pbench.eval.types import RunEvaluation


EFFORT_METRICS = ("path", "view", "run_path", "run_view")


def summarize_effort(runs: Sequence[RunEvaluation]) -> dict[str, Any]:
    """Summarize effort at each progress rank.

    Values are conditional on the run reaching the progress rank and recording
    the corresponding effort value.  Reach/value rates make the conditioning
    explicit for later reporting.
    """

    total_runs = len(runs)
    total_progress = _max_total_progress(runs)
    at_progress = {
        f"{metric}_to_progress": {
            str(rank): _summarize_metric_at_rank(
                runs,
                metric=metric,
                rank=rank,
                total_runs=total_runs,
            )
            for rank in range(1, total_progress + 1)
        }
        for metric in EFFORT_METRICS
    }
    totals = {}
    for metric in ("path", "view"):
        values = [run.records.get("effort", {}).get("metrics", {}).get(f"{metric}_total") for run in runs]
        known = [float(value) for value in values if value is not None]
        reported = [run.records.get("effort", {}).get("metrics", {}).get(f"reported_{metric}_total")
                    for run in runs]
        totals[metric] = {"total": sum(known) if values and len(known) == len(values) else None,
                          "reported_total": sum(value for value in reported if value is not None),
                          "mean": _mean(known),
                          "median": _median(known), "count": len(known),
                          "missing_runs": len(values) - len(known)}
    return {**at_progress, "totals": totals, "n": total_runs}


def _summarize_metric_at_rank(
    runs: Sequence[RunEvaluation],
    *,
    metric: str,
    rank: int,
    total_runs: int,
) -> dict[str, Any]:
    reached_count = 0
    values = []
    for run in runs:
        if _reached_rank(run, rank):
            reached_count += 1
        value = (
            run.records
            .get("effort", {})
            .get("metrics", {})
            .get(f"{metric}_to_progress", {})
            .get(str(rank))
        )
        if value is not None:
            values.append(float(value))

    return {
        "mean": _mean(values),
        "median": _median(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "count": len(values),
        "reached_count": reached_count,
        "reached_rate": None if total_runs == 0 else reached_count / total_runs,
        "value_rate": None if total_runs == 0 else len(values) / total_runs,
    }


def _max_total_progress(runs: Sequence[RunEvaluation]) -> int:
    totals = []
    for run in runs:
        total = run.records.get("effort", {}).get("metadata", {}).get("total_progress")
        if total is None:
            total = run.records.get("progress", {}).get("metadata", {}).get("total")
        if total is not None:
            totals.append(int(total))
    if totals:
        return max(totals)
    ranks = []
    for run in runs:
        path_values = (
            run.records
            .get("effort", {})
            .get("metrics", {})
            .get("path_to_progress", {})
        )
        ranks.extend(int(rank) for rank in path_values)
    return max(ranks, default=0)


def _reached_rank(run: RunEvaluation, rank: int) -> bool:
    series = run.records.get("effort", {}).get("series", {}).get("first_progress_events")
    if isinstance(series, list):
        return any(
            isinstance(item, dict) and item.get("rank") == rank
            for item in series
        )
    effort_metrics = run.records.get("effort", {}).get("metrics", {})
    return any(
        effort_metrics.get(f"{metric}_to_progress", {}).get(str(rank)) is not None
        for metric in EFFORT_METRICS
    )


def _mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    mid = len(sorted_values) // 2
    if len(sorted_values) % 2:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / 2.0
