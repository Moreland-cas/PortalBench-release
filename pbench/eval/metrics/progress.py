from __future__ import annotations

"""Progress metrics from checkpoint and exit-pass events plus the map spec.

Per-run metrics (pooled aggregation lives in ``aggregates.progress``):
- ``progress/max_normalized``: normalized longest completed progress prefix
  when a denominator is known; otherwise ``None``.
- ``progress/max_prefix``: highest reached rank, crediting all earlier ranks.
- ``progress/time_curve``: monotone best-so-far prefix in cumulative game time.
"""

from pbench.maps.core.progress import PROGRESS_SEMANTICS
from pbench.eval.types import EvalContext, MetricResult
from pbench.eval.events import admission_progress_ids, iter_events, iter_progress_observations, progress_id_to_rank


def compute_progress_metrics(ctx: EvalContext) -> MetricResult:
    """Compute progress metrics for one run."""

    id_to_rank = progress_id_to_rank(ctx.map_spec)
    denominator = len(set(id_to_rank.values()))
    max_prefix = 0
    time_curve = []
    call_curve = []
    unattributed = 0
    unknown_ids = sum(
        str(event.event.get("progress_id")) not in (id_to_rank.keys() | admission_progress_ids(ctx.map_spec))
        for event in iter_events(ctx.session, event_type="progress")
    )
    untimed_events = []
    for _, rank, event in iter_progress_observations(ctx.session, ctx.map_spec):
        progress_id = event.event.get("progress_id", "exit_door")

        # A reached checkpoint credits its whole prefix at this event's time.
        # Replays and deaths cannot reduce or accumulate the best rank.
        max_prefix = max(max_prefix, rank)
        calls = event.event.get("completed_model_calls")
        if type(calls) is int and calls >= 0:
            call_curve.append({"t": calls, "prefix": max_prefix})
        else:
            unattributed += 1
        if event.global_time is None:
            untimed_events.append({"progress_id": str(progress_id), "rank": rank})
            continue
        time_curve.append(
            {
                "t": float(event.global_time),
                "prefix": float(max_prefix),
                "normalized": None if denominator == 0 else max_prefix / denominator,
            }
        )

    value = None if denominator == 0 else max_prefix / denominator

    return MetricResult(
        name="progress",
        values={
            "progress/max_normalized": value,
            "progress/max_prefix": max_prefix,
        },
        metadata={
            "progress/total": denominator,
            "progress/semantics": PROGRESS_SEMANTICS,
        },
        series={
            "progress/time_curve": time_curve,
            "progress/call_curve": call_curve,
        },
        diagnostics={
            "untimed_progress_event_count": len(untimed_events),
            "unattributed_progress_event_count": unattributed,
            "unknown_progress_id_count": unknown_ids,
        },
    )
