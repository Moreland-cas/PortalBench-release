import pytest

from pbench.eval.metrics.information import compute_information_metrics, compute_information_timeline
from pbench.eval.session_loader import build_eval_context_from_memory


def context(lives, seen=("a", "b"), triggers=None):
    spec = {"map_id": "m", "seen": list(seen), "triggers": triggers or []}
    return build_eval_context_from_memory(session_payload={
        "schema_version": 4, "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 300},
        "lives": lives,
    }, map_spec=spec)


def seen_event(entity, time=None):
    return {"event_type": "seen", "seen_entity": entity, **({"life_time": time} if time is not None else {})}


def trigger_event(output, time=None):
    return {"event_type": "trigger", "trigger_entity": "button", "trigger_function": output,
            **({"life_time": time} if time is not None else {})}


def test_timeline_deduplicates_across_lives_and_matches_scalar_rates():
    ctx = context([
        {"life_id": 0, "time_end": 10, "seen": ["a"], "events": [
            seen_event("a", 2), seen_event("a", 3), seen_event("unannotated", 4), trigger_event("Pressed", 5)]},
        {"life_id": 1, "time_end": 4, "seen": ["a", "b"], "events": [
            seen_event("a", 1), trigger_event("Pressed", 1), seen_event("b", 2), trigger_event("Released", 3)]},
    ], triggers=[{"targetname": "button", "output": "Pressed"}, {"targetname": "button", "output": "Released"}])
    timeline = compute_information_timeline(ctx)
    scalar = compute_information_metrics(ctx).values
    assert [(p["time"], p["rate"]) for p in timeline["seen"]["points"]] == [(0, 0), (2, 0.5), (12, 1)]
    assert [(p["time"], p["rate"]) for p in timeline["trigger"]["points"]] == [(0, 0), (5, 0.5), (13, 1)]
    assert timeline["seen"]["rate"] == scalar["information/key_entity_seen_rate"]
    assert timeline["trigger"]["rate"] == scalar["information/key_entity_trigger_rate"]
    assert timeline["seen"]["untimed_hit_count"] == 0
    assert timeline["seen"]["points"][-1]["life"] == 1


def test_snapshot_only_and_untimed_hits_do_not_get_invented_timestamps():
    ctx = context([{"life_id": 0, "time_end": 10, "seen": ["a", "b"], "events": [
        seen_event("a"), seen_event("b", 4), trigger_event("Pressed"), trigger_event("Pressed", 8)]}],
        triggers=[{"targetname": "button", "output": "Pressed"}])
    timeline = compute_information_timeline(ctx)
    assert timeline["seen"]["rate"] == 1
    assert timeline["seen"]["points"][-1]["rate"] == 0.5
    assert timeline["seen"]["untimed_hit_count"] == 1
    assert timeline["trigger"]["untimed_hit_count"] == 1  # A later timestamp cannot locate the earlier hit.
    assert timeline["trigger"]["points"][-1]["time"] == 8


def test_empty_denominators_are_undefined_and_real_zero_coverage_stays_zero():
    ctx = context([{"life_id": 0, "events": []}], seen=())
    timeline = compute_information_timeline(ctx)
    assert timeline["seen"]["rate"] is None
    assert timeline["seen"]["points"] == []
    zero = compute_information_timeline(context([{"life_id": 0, "events": []}]))["seen"]
    assert zero["rate"] == 0
    assert zero["points"][0]["rate"] == 0


def test_earlier_snapshot_does_not_misrepresent_later_timed_hit_as_first_arrival():
    ctx = context([
        {"life_id": 0, "time_end": 10, "seen": ["a"], "events": []},
        {"life_id": 1, "time_end": 2, "seen": ["a"], "events": [seen_event("a", 1)]},
    ])
    series = compute_information_timeline(ctx)["seen"]
    assert series["rate"] == 0.5
    assert series["points"][-1]["time"] == 11
    assert series["untimed_hit_count"] == 1


def test_post_terminal_and_later_events_do_not_add_timed_credit():
    ctx = context([{"life_id": 0, "events": [
        seen_event("a", 1), {**seen_event("b", 2), "post_terminal": True},
        {"event_type": "task_terminal", "life_time": 3}, seen_event("b", 4),
    ]}])
    series = compute_information_timeline(ctx)["seen"]
    assert series["rate"] == pytest.approx(0.5)
    assert len(series["points"]) == 2
