"""Load recorded sessions and resolve maps from the current repository."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pbench.io import load_json
from pbench.maps.core.map_spec import load_map_spec as load_yaml_map_spec
from pbench.eval.records import EventRecord, LifeRecord, SessionRecord
from pbench.eval.types import EvalContext
from pbench.eval.events import (
    life_global_starts, event_life_time, event_global_time, as_int_or, as_float_or_none,
)


def load_session(path: str | Path) -> SessionRecord:
    """Load ``events.json`` and return a normalized ``SessionRecord``.

    Expected input format is the current ``BenchmarkRecord.to_dict`` schema:
    ``{"run": {...}, "lives": [...]}``.

    The implementation should:
    - Preserve the original JSON payload in ``SessionRecord.raw``.
    - Build ``LifeRecord`` objects in file order.
    - Compute ``global_start`` for each life from previous ``time_end`` values.
    - Build ``EventRecord`` objects with both ``life_time`` and ``global_time``.
    - Avoid dropping unknown event fields.
    """

    path = Path(path)
    return session_record_from_payload(load_json(path), path=path)


def session_record_from_payload(
    payload: dict[str, Any],
    *,
    path: str | Path = "<memory>",
) -> SessionRecord:
    """Normalize an in-memory ``BenchmarkRecord.to_dict()`` payload."""

    path = Path(path)
    if payload.get("schema_version") != 4:
        raise ValueError(f"{path}: session schema version must be 4")
    run = payload.get("run")
    lives_payload = payload.get("lives")
    if not isinstance(run, dict):
        raise ValueError(f"{path}: expected top-level 'run' object")
    if not isinstance(lives_payload, list):
        raise ValueError(f"{path}: expected top-level 'lives' list")

    starts = life_global_starts(lives_payload)
    lives: list[LifeRecord] = []
    for fallback_idx, life_payload in enumerate(lives_payload, start=1):
        if not isinstance(life_payload, dict):
            raise ValueError(f"{path}: life #{fallback_idx} must be an object")
        life_id = as_int_or(life_payload.get("life_id"), fallback_idx)
        global_start = starts.get(life_id, 0.0)

        raw_events = life_payload.get("events", [])
        if not isinstance(raw_events, list):
            raise ValueError(f"{path}: life {life_id} events must be a list")

        event_records = []
        placeholder_life = LifeRecord(
            life_id=life_id,
            time_start=as_float_or_none(life_payload.get("time_start")),
            time_end=as_float_or_none(life_payload.get("time_end")),
            global_start=global_start,
            events=(),
            seen=(),
        )
        for event_idx, raw_event in enumerate(raw_events):
            if not isinstance(raw_event, dict):
                raise ValueError(
                    f"{path}: life {life_id} event {event_idx} must be an object"
                )
            event_type = str(raw_event.get("event_type", "unknown"))
            life_time = event_life_time(raw_event)
            event_records.append(
                EventRecord(
                    life_id=life_id,
                    event_idx=event_idx,
                    event_type=event_type,
                    life_time=life_time,
                    global_time=event_global_time(placeholder_life, raw_event),
                    event=dict(raw_event),
                )
            )

        seen_payload = life_payload.get("seen", [])
        if not isinstance(seen_payload, list):
            seen_payload = []
        lives.append(
            LifeRecord(
                life_id=life_id,
                time_start=placeholder_life.time_start,
                time_end=placeholder_life.time_end,
                global_start=global_start,
                events=tuple(event_records),
                seen=tuple(str(item) for item in seen_payload),
                effort_end=life_payload.get("effort_end"),
            )
        )

    run_id = str(run.get("run_id", ""))
    map_id = str(run.get("map_id", ""))
    raw_map_spec_path = run.get("map_spec_path")
    map_spec_path = (
        None
        if raw_map_spec_path is None
        else (path.parent / Path(str(raw_map_spec_path)).expanduser()).resolve()
    )
    if not run_id:
        raise ValueError(f"{path}: missing run.run_id")
    if not map_id:
        raise ValueError(f"{path}: missing run.map_id")
    time_limit_seconds = _required_float(run, "time_limit_seconds", f"{path}: run")

    return SessionRecord(
        path=path,
        run_id=run_id,
        map_id=map_id,
        map_spec_path=map_spec_path,
        time_limit_seconds=time_limit_seconds,
        created_time=(
            None if run.get("created_time") is None else str(run.get("created_time"))
        ),
        lives=tuple(lives),
        raw=payload,
    )


def build_eval_context(
    *,
    session_path: str | Path,
) -> EvalContext:
    """Load a session and construct the shared context for all metrics."""

    session = load_session(session_path)
    map_spec = session_map_spec(session)
    return EvalContext(
        session=session,
        time_limit_seconds=session.time_limit_seconds,
        map_spec=map_spec,
        map_spec_source="repository",
    )


def build_eval_context_from_memory(
    *,
    session_payload: dict[str, Any],
    map_spec: dict[str, Any] | None = None,
    session_path: str | Path = "<memory>",
) -> EvalContext:
    """Construct evaluation context from an in-memory session payload."""

    session = session_record_from_payload(session_payload, path=session_path)
    resolved_map_spec = (
        map_spec
        if map_spec is not None
        else session_map_spec(session)
    )
    return EvalContext(
        session=session,
        time_limit_seconds=session.time_limit_seconds,
        map_spec=resolved_map_spec,
        map_spec_source="explicit" if map_spec is not None else "repository",
    )


def session_map_spec(session: SessionRecord) -> dict[str, Any]:
    """Resolve by map ID in repository specs, ignoring legacy snapshots/paths.

    Re-evaluation therefore uses the annotations currently installed, which may
    differ from those used when the gameplay events were recorded.
    """
    return load_yaml_map_spec(session.map_id)


def _required_float(payload: dict[str, Any], key: str, context: str) -> float:
    value = as_float_or_none(payload.get(key))
    if value is None:
        raise ValueError(f"{context}: missing or invalid {key}")
    return value
