from __future__ import annotations

"""Cross-run aggregation for penalty metrics."""

from collections.abc import Sequence
from typing import Any

from pbench.eval.types import RunEvaluation


TOTAL_METRICS = (
    "death_count",
    "portal_spawned_count",
    "cube_fizzled_count",
)
PROGRESS_METRICS = ("portal_spawned", "cube_fizzled")


def summarize_penalty(runs: Sequence[RunEvaluation]) -> dict[str, Any]:
    """Summarize penalty counts across runs."""

    total_runs = len(runs)
    total_progress = _max_total_progress(runs)
    return {
        "totals": {
            metric: _summarize_values(_numeric_metric_values(runs, metric))
            for metric in TOTAL_METRICS
        },
        "at_progress": {
            metric: {
                str(rank): _summarize_metric_at_rank(
                    runs,
                    metric=metric,
                    rank=rank,
                    total_runs=total_runs,
                )
                for rank in range(1, total_progress + 1)
            }
            for metric in PROGRESS_METRICS
        },
        "total_progress": total_progress,
        "n": total_runs,
    }


def _summarize_metric_at_rank(
    runs: Sequence[RunEvaluation],
    *,
    metric: str,
    rank: int,
    total_runs: int,
) -> dict[str, Any]:
    reached_count = 0
    values = []
    key = f"{metric}@p{rank}"

    for run in runs:
        if _reached_rank(run, rank):
            reached_count += 1
        value = _metric(run, key)
        if value is not None:
            values.append(float(value))

    summary = _summarize_values(values)
    summary.update(
        {
            "reached_count": reached_count,
            "reached_rate": None if total_runs == 0 else reached_count / total_runs,
            "value_rate": None if total_runs == 0 else len(values) / total_runs,
        }
    )
    return summary


def _numeric_metric_values(
    runs: Sequence[RunEvaluation],
    key: str,
) -> list[float]:
    values = []
    for run in runs:
        value = _metric(run, key)
        if value is not None:
            values.append(float(value))
    return values


def _metric(run: RunEvaluation, key: str) -> Any:
    return run.records.get("penalty", {}).get("metrics", {}).get(key)


def _max_total_progress(runs: Sequence[RunEvaluation]) -> int:
    totals = [
        int(total)
        for run in runs
        if (total := run.records.get("penalty", {}).get("metadata", {}).get("total_progress"))
        is not None
    ]
    if totals:
        return max(totals)

    ranks = []
    for run in runs:
        metrics = run.records.get("penalty", {}).get("metrics", {})
        for key in metrics:
            rank = _rank_from_progress_key(key)
            if rank is not None:
                ranks.append(rank)
    return max(ranks, default=0)


def _rank_from_progress_key(key: str) -> int | None:
    marker = "@p"
    if marker not in key:
        return None
    suffix = key.rsplit(marker, 1)[1]
    try:
        return int(suffix)
    except ValueError:
        return None


def _reached_rank(run: RunEvaluation, rank: int) -> bool:
    series = run.records.get("penalty", {}).get("series", {}).get("first_progress_penalties")
    if isinstance(series, list):
        return any(
            isinstance(item, dict) and item.get("rank") == rank
            for item in series
        )
    metrics = run.records.get("penalty", {}).get("metrics", {})
    return any(metrics.get(f"{metric}@p{rank}") is not None for metric in PROGRESS_METRICS)


def _summarize_values(values: Sequence[float]) -> dict[str, Any]:
    return {
        "mean": _mean(values),
        "median": _median(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "sum": sum(values),
        "count": len(values),
    }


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
