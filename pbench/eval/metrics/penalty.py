from __future__ import annotations

"""Penalty metrics from negative or costly session events."""

from typing import Any

from pbench.eval.types import EvalContext, MetricResult
from pbench.eval.events import admission_progress_ids, iter_events, iter_progress_credits, progress_id_to_rank


CUBE_FIZZLE_DEVICES = frozenset(("cube", "monster_box"))


def compute_penalty_metrics(ctx: EvalContext) -> MetricResult:
    """Compute penalty metrics for one run."""

    id_to_rank = progress_id_to_rank(ctx.map_spec)
    total_progress = len(set(id_to_rank.values()))
    ordered_events = tuple(enumerate(iter_events(ctx.session)))

    death_count = 0
    portal_spawned_count = 0
    cube_fizzled_count = 0
    first_progress_penalties = []
    unknown_progress_ids = [
        str(event.event.get("progress_id")) for _, event in ordered_events
        if event.event_type == "progress"
        and str(event.event.get("progress_id")) not in (id_to_rank.keys() | admission_progress_ids(ctx.map_spec))
    ]

    values: dict[str, Any] = {}
    penalty_snapshots: list[dict[str, Any]] = []

    for event_order, event in ordered_events:
        if event.event_type == "player_death":
            death_count += 1
        elif _is_portal_placed_event(event.event):
            portal_spawned_count += 1
        elif _is_cube_fizzled_event(event.event):
            cube_fizzled_count += 1

        penalty_snapshots.append(
            {
                "event_order": event_order,
                "t": event.global_time,
                "portal_spawned_count": portal_spawned_count,
                "cube_fizzled_count": cube_fizzled_count,
            }
        )

    for event_order, rank, event in iter_progress_credits(ctx.session, ctx.map_spec):
        snapshot = _penalty_snapshot_at(
            penalty_snapshots,
            progress_order=event_order,
            progress_time=event.global_time,
        )
        progress_portal_spawned_count = snapshot["portal_spawned_count"]
        progress_cube_fizzled_count = snapshot["cube_fizzled_count"]
        values[f"penalty/portal_spawned@p{rank}"] = progress_portal_spawned_count
        values[f"penalty/cube_fizzled@p{rank}"] = progress_cube_fizzled_count
        first_progress_penalties.append(
            {
                "rank": rank,
                "progress_id": str(event.event.get("progress_id")),
                "t": event.global_time,
                "portal_spawned_count": progress_portal_spawned_count,
                "cube_fizzled_count": progress_cube_fizzled_count,
            }
        )

    values.update(
        {
            "penalty/death_count": death_count,
            "penalty/portal_spawned_count": portal_spawned_count,
            "penalty/cube_fizzled_count": cube_fizzled_count,
        }
    )

    return MetricResult(
        name="penalty",
        values=values,
        metadata={
            "penalty/total_progress": total_progress,
        },
        series={
            "penalty/first_progress_penalties": first_progress_penalties,
        },
        diagnostics={
            "penalty_unknown_progress_id_count": len(unknown_progress_ids),
        },
    )


def _is_cube_fizzled_event(payload: dict[str, Any]) -> bool:
    """Return true for cube or monster-box OnFizzled device events."""

    if payload.get("event_type") != "event":
        return False
    device = str(payload.get("device", ""))
    trigger_function = str(payload.get("trigger_function", ""))
    return device in CUBE_FIZZLE_DEVICES and trigger_function == "OnFizzled"


def _is_portal_placed_event(payload: dict[str, Any]) -> bool:
    """Return true for successful portal placement device events."""
    return (
        payload.get("event_type") == "event"
        and payload.get("device") == "portal"
        and payload.get("trigger_function") == "OnPlacedSuccessfully"
    )


def _penalty_snapshot_at(
    snapshots: list[dict[str, Any]],
    *,
    progress_order: int,
    progress_time: float | None,
) -> dict[str, Any]:
    fallback = {
        "portal_spawned_count": 0,
        "cube_fizzled_count": 0,
    }
    selected = None
    for snapshot in snapshots:
        if progress_time is None:
            if snapshot["event_order"] >= progress_order:
                break
            selected = snapshot
            continue
        snapshot_time = snapshot.get("t")
        if snapshot_time is not None and snapshot_time <= progress_time:
            selected = snapshot
        elif snapshot_time is None and snapshot["event_order"] < progress_order:
            selected = snapshot
    return fallback if selected is None else selected
