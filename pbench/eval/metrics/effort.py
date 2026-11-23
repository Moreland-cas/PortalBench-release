from __future__ import annotations

"""Effort metrics at first arrival to progress milestones."""

from typing import Any
import math

from pbench.eval.records import EventRecord
from pbench.eval.types import EvalContext, MetricResult
from pbench.eval.events import admission_progress_ids, iter_events, iter_progress_credits, progress_id_to_rank


PATH_KEY = "path_integral"
YAW_KEY = "yaw_integral"
PITCH_KEY = "pitch_integral"


def compute_effort_metrics(ctx: EvalContext) -> MetricResult:
    """Compute movement/view effort at first arrival to each progress rank."""

    id_to_rank = progress_id_to_rank(ctx.map_spec)
    total_progress = len(set(id_to_rank.values()))
    first_by_rank: dict[int, EventRecord] = {
        rank: event for _, rank, event in iter_progress_credits(ctx.session, ctx.map_spec)
    }
    offsets = {}
    path_offset = view_offset = 0.0
    life_totals = []
    for life in ctx.session.lives:
        offsets[life.life_id] = (path_offset, view_offset)
        # A death can create an unstarted, empty next life; it has no cost.
        if (life.time_start is None and not life.events and life.effort_end is None
                and life.time_end in (None, 0)):
            continue
        snapshot = life.effort_end if isinstance(life.effort_end, dict) else {}
        path = _float_or_none(snapshot.get(PATH_KEY))
        yaw = _float_or_none(snapshot.get(YAW_KEY))
        pitch = _float_or_none(snapshot.get(PITCH_KEY))
        valid = _sampling_complete(snapshot)
        path = path if valid else None
        view = yaw + pitch if valid and yaw is not None and pitch is not None else None
        path_offset = path_offset + path if path_offset is not None and path is not None else None
        view_offset = view_offset + view if view_offset is not None and view is not None else None
        life_totals.append({"life_id": life.life_id, "path": path, "view": view,
                            "yaw": yaw if valid else None, "pitch": pitch if valid else None,
                            "snapshot_present": bool(snapshot), "sampling_complete": valid})
    duplicate_events = []
    unknown_progress_ids = []
    observed_ranks: set[int] = set()

    for event in iter_events(ctx.session, event_type="progress"):
        progress_id = event.event.get("progress_id")
        rank = id_to_rank.get(str(progress_id))
        if rank is None:
            if str(progress_id) in admission_progress_ids(ctx.map_spec):
                continue
            unknown_progress_ids.append(str(progress_id))
            continue
        if rank in observed_ranks:
            duplicate_events.append(
                {
                    "progress_id": str(progress_id),
                    "rank": rank,
                    "life_id": event.life_id,
                    "event_idx": event.event_idx,
                }
            )
            continue
        observed_ranks.add(rank)

    values: dict[str, Any] = {}
    first_progress_events = []
    missing = []
    for rank in sorted(first_by_rank):
        event = first_by_rank[rank]
        effort = event.event.get("effort")
        effort_payload = effort if isinstance(effort, dict) else {}
        path = _float_or_none(effort_payload.get(PATH_KEY))
        yaw = _float_or_none(effort_payload.get(YAW_KEY))
        pitch = _float_or_none(effort_payload.get(PITCH_KEY))
        view = None if yaw is None or pitch is None else yaw + pitch
        prior_path, prior_view = offsets[event.life_id]
        if _sampling_complete(effort_payload) and path is not None and prior_path is not None:
            values[f"effort/run_path_to_progress/{rank}"] = prior_path + path
        if _sampling_complete(effort_payload) and view is not None and prior_view is not None:
            values[f"effort/run_view_to_progress/{rank}"] = prior_view + view

        if path is None:
            missing.append({"rank": rank, "metric": "path", "key": f"effort.{PATH_KEY}"})
        else:
            values[f"effort/path_to_progress/{rank}"] = path
        if view is None:
            missing.append(
                {
                    "rank": rank,
                    "metric": "view",
                    "keys": [f"effort.{YAW_KEY}", f"effort.{PITCH_KEY}"],
                }
            )
        else:
            values[f"effort/view_to_progress/{rank}"] = view

        first_progress_events.append(
            {
                "rank": rank,
                "progress_id": str(event.event.get("progress_id")),
                "t": event.global_time,
                "path": path,
                "view": view,
                "yaw_integral": yaw,
                "pitch_integral": pitch,
            }
        )

    values.update({"effort/path_total": path_offset if life_totals else None,
                   "effort/view_total": view_offset if life_totals else None,
                   "effort/reported_path_total": sum(row["path"] for row in life_totals if row["path"] is not None),
                   "effort/reported_view_total": sum(row["view"] for row in life_totals if row["view"] is not None)})
    return MetricResult(
        name="effort",
        values=values,
        metadata={
            "effort/total_progress": total_progress,
            "effort/path_version": "velocity_trapezoid_v2",
            "effort/local_to_progress_scope": "current_life",
            "effort/run_to_progress_scope": "all_prior_lives_plus_current_life",
        },
        series={
            "effort/first_progress_events": first_progress_events,
            "effort/life_totals": life_totals,
        },
        diagnostics={
            "effort_missing_values": missing,
            "effort_duplicate_progress_event_count": len(duplicate_events),
            "effort_unknown_progress_id_count": len(unknown_progress_ids),
            "effort_missing_end_lives": [row["life_id"] for row in life_totals if not row["snapshot_present"]],
            "effort_incomplete_sampling_lives": [row["life_id"] for row in life_totals if not row["sampling_complete"]],
        },
    )


def _float_or_none(value: Any) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _sampling_complete(snapshot: dict[str, Any]) -> bool:
    count = snapshot.get("sample_count")
    valid_count = snapshot.get("valid_sample_count")
    return (snapshot.get("version") == "velocity_trapezoid_v2"
            and type(count) is int and type(valid_count) is int
            and count == valid_count and count > 0
            and _float_or_none(snapshot.get("missing_interval_seconds")) == 0)
