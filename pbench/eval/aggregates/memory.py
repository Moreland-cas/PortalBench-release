from __future__ import annotations

"""Cross-run aggregation for the model-managed notebook (memory)."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from pbench.eval.runlog import RunLog

EVOLUTION_DECILES = 10


def summarize_memory(logs: Sequence[RunLog]) -> dict[str, Any]:
    """Summarize notebook usage, budget utilization, and evolution.

    Snapshot fields come from ``run_end.memory``; the per-update history
    (``memory_update.report``) feeds churn (mean absolute char change per
    update) and the evolution curve, which pools updates by their
    position within the run (deciles of decision index) so runs of
    different lengths stay comparable.
    """

    active = [log for log in logs if log.memory.enabled and log.memory.end]
    end_values = [log.memory.end or {} for log in active]

    summary: dict[str, Any] = {
        "n": len(logs),
        "n_enabled": len(active),
        "budget_chars": max(
            (log.memory.max_chars for log in active
             if log.memory.max_chars is not None),
            default=None),
        "budget_images": max(
            (log.memory.max_images for log in active
             if log.memory.max_images is not None),
            default=None),
        "updates_per_run": _distribution(
            _end_field(end_values, "updates")),
        "kept_previous_per_run": _distribution(
            _end_field(end_values, "kept_previous")),
        "truncated_updates_total": sum(
            _end_field(end_values, "truncated_updates")),
        "dropped_images_total": sum(
            _end_field(end_values, "dropped_images_total")),
        "final_text_chars_per_run": _distribution(
            _end_field(end_values, "final_text_chars")),
        "final_image_count_per_run": _distribution(
            _end_field(end_values, "final_image_count")),
        "churn_chars_per_update": _mean([
            _run_churn(log) for log in active
        ]),
    }
    utilization_chars = [
        float(end.get("final_text_chars", 0)) / log.memory.max_chars
        for log, end in zip(active, end_values)
        if log.memory.max_chars
    ]
    utilization_images = [
        float(end.get("final_image_count", 0)) / log.memory.max_images
        for log, end in zip(active, end_values)
        if log.memory.max_images
    ]
    summary["budget_utilization_chars"] = _mean(utilization_chars)
    summary["budget_utilization_images"] = _mean(utilization_images)
    summary["evolution"] = _evolution_curve(active)
    return summary


def _evolution_curve(
    logs: Sequence[RunLog],
) -> list[dict[str, Any]]:
    chars_by_bucket: dict[int, list[int]] = defaultdict(list)
    images_by_bucket: dict[int, list[int]] = defaultdict(list)
    for log in logs:
        if log.decisions <= 0:
            continue
        for update in log.memory.updates:
            fraction = update.step / log.decisions
            bucket = min(EVOLUTION_DECILES - 1, int(fraction * EVOLUTION_DECILES))
            chars_by_bucket[bucket].append(update.text_chars)
            images_by_bucket[bucket].append(update.image_count)
    return [
        {
            "progress": (bucket + 1) / EVOLUTION_DECILES,
            "mean_text_chars": _mean(chars_by_bucket.get(bucket, ())),
            "mean_image_count": _mean(images_by_bucket.get(bucket, ())),
            "n": len(chars_by_bucket.get(bucket, ())),
        }
        for bucket in range(EVOLUTION_DECILES)
    ]


def _run_churn(log: RunLog) -> float | None:
    chars = [update.text_chars for update in log.memory.updates]
    if len(chars) < 2:
        return None
    deltas = [
        abs(chars[index] - chars[index - 1])
        for index in range(1, len(chars))
    ]
    return sum(deltas) / len(deltas)


def _end_field(
    end_values: Sequence[Mapping[str, Any]],
    key: str,
) -> list[float]:
    return [
        float(end[key])
        for end in end_values
        if isinstance(end.get(key), (int, float))
    ]


def _distribution(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    n = len(ordered)
    mid = n // 2
    median = ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return {
        "mean": sum(ordered) / n,
        "median": median,
        "min": ordered[0],
        "max": ordered[-1],
        "count": n,
    }


def _mean(values: Sequence[float]) -> float | None:
    values = [float(value) for value in values if value is not None]
    if not values:
        return None
    return sum(values) / len(values)
