"""Event queries and life-relative/global time conversion for offline metrics."""
from __future__ import annotations

from typing import Any, Iterable
from dataclasses import replace
import math

from pbench.eval.records import EventRecord, LifeRecord, SessionRecord
from pbench.maps.core.completion import is_exit_door_pass_event
from pbench.maps.core.progress import scored_progress, admission_progress_ids


def life_global_starts(lives_payload: Iterable[dict[str, Any]]) -> dict[int, float]:
    """Return ``life_id -> global_start`` from raw life dictionaries.

    A life with a ``time_end`` contributes that many seconds to the next life's
    global offset.  Missing ``time_end`` values do not advance later offsets.
    """

    starts: dict[int, float] = {}
    offset = 0.0
    for fallback_idx, life in enumerate(lives_payload, start=1):
        life_id = as_int_or(life.get("life_id"), fallback_idx)
        starts[life_id] = offset
        time_end = as_float_or_none(life.get("time_end"))
        if time_end is not None:
            offset += time_end
    return starts


def event_life_time(event: dict[str, Any]) -> float | None:
    """Extract ``life_time`` from one raw event.

    Return ``None`` when the field is missing or cannot be interpreted as a
    float.  Metric code should handle ``None`` explicitly instead of assuming
    all events have timestamps.
    """

    return as_float_or_none(event.get("life_time"))


def event_global_time(life: LifeRecord, event: dict[str, Any]) -> float | None:
    """Convert one event's life-relative time to global play time."""

    stored_game_time = as_float_or_none(event.get("game_time"))
    if stored_game_time is not None:
        return stored_game_time
    life_time = event_life_time(event)
    if life_time is None:
        return None
    return life.global_start + life_time


def iter_events(
    session: SessionRecord,
    *,
    event_type: str | None = None,
) -> Iterable[EventRecord]:
    """Yield events across all lives in chronological file order.

    If ``event_type`` is provided, yield only matching events.
    """

    for life in session.lives:
        for event in life.events:
            if event.event.get("post_terminal"):
                continue
            if event_type is None or event.event_type == event_type:
                yield event
            if event.event_type == "task_terminal":
                return


def first_event(
    session: SessionRecord,
    *,
    event_type: str,
) -> EventRecord | None:
    """Return the first event of a given type across all lives."""

    return next(iter_events(session, event_type=event_type), None)


def count_events(
    session: SessionRecord,
    *,
    event_type: str,
) -> int:
    """Count stored events of a given type across all lives."""

    return sum(1 for _ in iter_events(session, event_type=event_type))


def final_progress_id(map_spec: dict[str, Any] | None) -> str | None:
    """Return the id/index of the last progress milestone in a map spec."""

    if not map_spec:
        return None
    progress = scored_progress(map_spec)
    if not isinstance(progress, list) or not progress:
        return None
    last = progress[-1]
    if not isinstance(last, dict):
        return None
    value = last.get("id", last.get("index"))
    if value is None:
        return None
    return str(value)


def progress_id_to_rank(map_spec: dict[str, Any] | None) -> dict[str, int]:
    """Map progress event IDs to 1-based milestone ranks from the YAML spec."""

    if not map_spec:
        return {}
    progress = scored_progress(map_spec)
    if not isinstance(progress, list):
        return {}

    ids: dict[str, int] = {}
    for i, spec in enumerate(progress, start=1):
        if not isinstance(spec, dict):
            continue
        spec_id = spec.get("id")
        if spec_id is not None:
            ids[str(spec_id)] = i
        index = spec.get("index")
        if index is not None:
            ids[str(index)] = i
    return ids


def iter_progress_observations(
    session: SessionRecord,
    map_spec: dict[str, Any] | None,
) -> Iterable[tuple[int, int, EventRecord]]:
    """Yield checkpoint observations, treating an exit pass as the final rank."""
    id_to_rank = progress_id_to_rank(map_spec)
    total = max(id_to_rank.values(), default=0)
    for event_order, event in enumerate(iter_events(session)):
        rank = (id_to_rank.get(str(event.event.get("progress_id")))
                if event.event_type == "progress" else None)
        if total and is_exit_door_pass_event(event.event, map_spec):
            rank = total
        if rank is not None:
            yield event_order, rank, event


def iter_progress_credits(
    session: SessionRecord,
    map_spec: dict[str, Any] | None,
) -> Iterable[tuple[int, int, EventRecord]]:
    """Yield (event order, credited rank, source event) on first prefix arrival.

    A checkpoint credits every earlier rank at its arrival, across life
    restarts. Keep the original event as the source of time, effort and life
    attribution; do not rewrite the recorded stream or replace earlier credit.
    An exit pass credits the final rank. Unknown IDs and events after terminal
    settlement cannot grant credit.
    """
    highest = 0
    for event_order, rank, event in iter_progress_observations(session, map_spec):
        if rank <= highest:
            continue
        if is_exit_door_pass_event(event.event, map_spec):
            # Door events may lack effort. Use a snapshot from the same terminal
            # state when available; never borrow from later simulation.
            payload = dict(event.event)
            payload["progress_id"] = final_progress_id(map_spec)
            if not isinstance(payload.get("effort"), dict) or not payload["effort"]:
                life = next(life for life in session.lives if life.life_id == event.life_id)
                for candidate in life.events[event.event_idx + 1:]:
                    if candidate.event.get("post_terminal"):
                        continue
                    if (event.global_time is not None and candidate.global_time is not None
                            and math.isclose(event.global_time, candidate.global_time,
                                             rel_tol=0, abs_tol=1e-4)
                            and isinstance(candidate.event.get("effort"), dict)
                            and candidate.event["effort"]):
                        payload["effort"] = candidate.event["effort"]
                        break
                    if candidate.event_type == "task_terminal":
                        break
            event = replace(event, event=payload)
        for credited_rank in range(highest + 1, rank + 1):
            yield event_order, credited_rank, event
        highest = rank


def session_success(
    session: SessionRecord,
    map_spec: dict[str, Any] | None,
) -> bool:
    """Return whether a progress or exit-door completion occurred in budget."""

    return success_event(session, map_spec) is not None


def success_time(
    session: SessionRecord,
    map_spec: dict[str, Any] | None,
) -> float | None:
    """Return global time of the first in-budget completion signal."""

    event = success_event(session, map_spec)
    if event is None:
        return None
    return event.global_time


def success_event(
    session: SessionRecord,
    map_spec: dict[str, Any] | None,
) -> EventRecord | None:
    """Return the first progress or exit-door completion within the run budget.

    Older sessions without count_agent_time retain gameplay-only accounting.
    Keep out-of-budget events in the session for diagnostics and other metrics.
    """

    ranks = progress_id_to_rank(map_spec)
    final_rank = max(ranks.values(), default=None)
    for event in iter_events(session):
        final_progress = (final_rank is not None and event.event_type == "progress"
                          and ranks.get(str(event.event.get("progress_id"))) == final_rank)
        if final_progress or is_exit_door_pass_event(event.event, map_spec):
            elapsed = event.global_time
            if elapsed is None or not math.isfinite(elapsed) or elapsed < 0:
                continue
            if session.raw.get("run", {}).get("count_agent_time", False):
                agent_time = as_float_or_none(event.event.get("agent_time_before_event"))
                if agent_time is None or not math.isfinite(agent_time) or agent_time < 0:
                    continue
                elapsed += agent_time
            if elapsed <= session.time_limit_seconds:
                return event
    return None


def as_float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_int_or(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback
