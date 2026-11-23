from __future__ import annotations

"""Information acquisition metrics from ``seen`` and ``trigger`` events.

Coverage uses the frozen map's ``seen`` and ``triggers`` sets. Hits are deduplicated
across all lives within a run; an empty set produces an undefined (``None``) rate.
Cross-run aggregation sums these run-local hits and denominators.
"""

from typing import Any

from pbench.eval.types import EvalContext, MetricResult
from pbench.eval.events import count_events, iter_events


def compute_information_metrics(ctx: EvalContext) -> MetricResult:
    """Compute information acquisition metrics for one run."""

    seen_count = count_events(ctx.session, event_type="seen")
    trigger_count = count_events(ctx.session, event_type="trigger")
    key_seen = _key_entities(ctx.map_spec)
    observed_seen = _observed_seen_entities(ctx)
    seen_hits = key_seen & observed_seen

    key_triggers = _key_triggers(ctx.map_spec)
    observed_triggers = _observed_triggers(ctx)
    trigger_hits = key_triggers & observed_triggers

    seen_rate = None if not key_seen else len(seen_hits) / len(key_seen)
    trigger_rate = None if not key_triggers else len(trigger_hits) / len(key_triggers)

    return MetricResult(
        name="information",
        values={
            "information/seen_count": seen_count,
            "information/trigger_count": trigger_count,
            "information/key_entity_seen_rate": seen_rate,
            "information/key_entity_seen_count": len(seen_hits),
            "information/key_entity_trigger_rate": trigger_rate,
            "information/key_entity_trigger_count": len(trigger_hits),
        },
        metadata={
            "information/key_entity_total": len(key_seen),
            "information/key_trigger_total": len(key_triggers),
        },
    )


def compute_information_timeline(ctx: EvalContext) -> dict[str, dict[str, Any]]:
    """Cumulative run-local coverage at first recorded, timed hits.

    Match scalar coverage's frozen denominators and cross-life deduplication.
    Snapshot-only or untimed hits cannot establish a first-arrival time; keep
    their scalar credit, but flag the plotted timed coverage as a lower bound.
    Each change retains its source event for attribution to a decision.
    """
    keys = {"seen": _key_entities(ctx.map_spec), "trigger": _key_triggers(ctx.map_spec)}
    observed = {"seen": _observed_seen_entities(ctx), "trigger": _observed_triggers(ctx)}
    first_timed, untimed = {k: {} for k in keys}, {k: set() for k in keys}
    for event in iter_events(ctx.session):
        kind = event.event_type
        if kind not in keys:
            continue
        identity = (str(event.event.get("seen_entity", "")) if kind == "seen"
                    else (str(event.event.get("trigger_entity", "")),
                          str(event.event.get("trigger_function", ""))))
        if identity not in keys[kind]:
            continue
        if event.global_time is None:
            untimed[kind].add(identity)
        elif identity not in first_timed[kind] or event.global_time < first_timed[kind][identity].global_time:
            first_timed[kind][identity] = event
    life_order = {life.life_id: i for i, life in enumerate(ctx.session.lives)}
    for life in ctx.session.lives:
        for identity in life.seen:
            timed = first_timed["seen"].get(identity)
            # A previous life's terminal snapshot proves an earlier encounter,
            # even if the only timestamped sighting is in a later life.
            if timed and life_order[life.life_id] < life_order[timed.life_id]:
                untimed["seen"].add(identity)
    timelines = {}
    for kind, denominator in keys.items():
        total = len(denominator)
        hits = denominator & observed[kind]
        dated = first_timed[kind]
        points = [{"time": 0.0, "count": 0, "rate": 0.0, "life": None,
                   "event_idx": None, "completed_model_calls": None}] if total else []
        for count, event in enumerate(sorted(dated.values(), key=lambda e: (e.global_time, e.life_id, e.event_idx)), 1):
            points.append({"time": event.global_time, "count": count, "rate": count / total,
                           "life": event.life_id, "event_idx": event.event_idx,
                           "completed_model_calls": event.event.get("completed_model_calls")})
        timelines[kind] = {"total": total, "hit_count": len(hits),
                           "rate": len(hits) / total if total else None,
                           "untimed_hit_count": len((hits - dated.keys()) | untimed[kind]),
                           "points": points}
    return timelines


def _key_entities(map_spec: dict[str, Any] | None) -> set[str]:
    if not map_spec:
        return set()
    seen_specs = map_spec.get("seen")
    if not isinstance(seen_specs, list):
        return set()
    keys = set()
    for spec in seen_specs:
        targetname = _targetname(spec)
        if targetname:
            keys.add(targetname)
    return keys


def _key_triggers(map_spec: dict[str, Any] | None) -> set[tuple[str, str]]:
    if not map_spec:
        return set()
    trigger_specs = map_spec.get("triggers")
    if not isinstance(trigger_specs, list):
        return set()
    keys = set()
    for spec in trigger_specs:
        if not isinstance(spec, dict):
            continue
        targetname = spec.get("targetname")
        output = spec.get("output")
        if targetname and output:
            keys.add((str(targetname), str(output)))
    return keys


def _observed_seen_entities(ctx: EvalContext) -> set[str]:
    observed = set()
    for life in ctx.session.lives:
        observed.update(life.seen)
    for event in iter_events(ctx.session, event_type="seen"):
        seen_entity = event.event.get("seen_entity")
        if seen_entity:
            observed.add(str(seen_entity))
    return observed


def _observed_triggers(ctx: EvalContext) -> set[tuple[str, str]]:
    observed = set()
    for event in iter_events(ctx.session, event_type="trigger"):
        targetname = event.event.get("trigger_entity")
        output = event.event.get("trigger_function")
        if targetname and output:
            observed.add((str(targetname), str(output)))
    return observed


def _targetname(spec: Any) -> str | None:
    if isinstance(spec, str):
        return spec
    if isinstance(spec, list) and spec:
        return str(spec[0])
    if isinstance(spec, dict):
        for key in ("targetname", "targetname", "name", "id"):
            value = spec.get(key)
            if value:
                return str(value)
    return None
