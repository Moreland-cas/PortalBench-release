"""Additive token deltas; materialize one cumulative curve only when plotting."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from pbench.eval.runlog import RunLog


def summarize_token_timeline(
    logs: Sequence[RunLog | None], *, budget_seconds: float | None,
) -> dict[str, Any]:
    """Pool the exact progress cohort, retaining missing logs and unknown usage.

    Deltas and unknown-attempt counters are additive across independent runs.
    No per-run cumulative curves or sampled time grids are constructed.
    """
    if budget_seconds is not None and (not math.isfinite(budget_seconds) or budget_seconds < 0):
        raise ValueError("token timeline budget must be finite and nonnegative")
    present = [log for log in logs if log is not None]
    events: dict[float, dict[str, Any]] = {}
    untimed = _empty_delta()
    coverage = {
        "missing_run_logs": len(logs) - len(present),
        "missing_run_end_runs": sum(not log.run_end_present for log in present),
        "incomplete_trace_runs": sum(not log.usage.trace_complete for log in present),
        "model_responses": sum(log.usage.calls for log in present),
        "missing_input_usage_calls": sum(log.usage.missing_prompt_usage_calls for log in present),
        "missing_output_usage_calls": sum(log.usage.missing_completion_usage_calls for log in present),
        "failed_attempts": sum(log.usage.failed_attempts for log in present),
        "unrecorded_responses": sum(log.usage.unrecorded_response_count for log in present),
        "invalid_records": sum(log.usage.invalid_record_count for log in present),
        "untimed_responses": 0,
        "untimed_failed_attempts": 0,
    }
    for log in present:
        for event in log.usage.events:
            t = event.game_time_seconds
            if t is None:
                coverage["untimed_failed_attempts" if event.failed else "untimed_responses"] += 1
                delta = untimed
            else:
                # Preserve all events for reuse; clipping belongs to the plot.
                delta = events.setdefault(t, _empty_delta())
            for field, value in (("input", event.prompt_tokens),
                                 ("output", event.completion_tokens)):
                if value is None:
                    delta[f"unknown_{field}_attempts"] += 1
                else:
                    delta[f"reported_{field}_tokens"] += value
            delta["failed_attempts"] += event.failed
            if event.cost_usd is None:
                delta["unknown_cost_attempts"] += 1
            else:
                delta["reported_cost_usd"] += event.cost_usd
    complete = bool(logs) and not any(coverage[key] for key in (
        "missing_run_logs", "incomplete_trace_runs", "missing_input_usage_calls",
        "missing_output_usage_calls", "failed_attempts", "untimed_responses",
        "untimed_failed_attempts"))
    return {
        "clock": "cumulative_game_seconds",
        "budget_seconds": budget_seconds,
        "n": len(logs),
        "n_with_logs": len(present),
        "complete": complete,
        "coverage": coverage,
        "events": [{"t": t, **delta} for t, delta in events.items()],
        "untimed": untimed,
    }


def _empty_delta() -> dict[str, Any]:
    return {"reported_input_tokens": 0.0, "reported_output_tokens": 0.0,
            "unknown_input_attempts": 0, "unknown_output_attempts": 0,
            "failed_attempts": 0, "reported_cost_usd": 0.0, "unknown_cost_attempts": 0}


def cumulative_token_curve(timeline: dict[str, Any]) -> dict[str, Any]:
    """Sort sparse deltas once and prefix-sum; unknown values remain JSON null.

    Returned coordinates can be plotted with ``step(..., where='post')``.
    Tokens from cached input and reasoning are already in input/output usage.
    """
    events = sorted(timeline["events"], key=lambda event: event["t"])
    budget = timeline["budget_seconds"]
    if budget is None:
        budget = max((event["t"] for event in events), default=0.0)
    times = sorted({0.0, float(budget), *(event["t"] for event in events
                                         if 0 <= event["t"] <= budget)})
    coverage = timeline["coverage"]
    located = not (coverage["untimed_responses"] or coverage["untimed_failed_attempts"])
    known = bool(timeline["n"]) and not (coverage["missing_run_logs"]
                                             or coverage["incomplete_trace_runs"]) and located
    input_known = output_known = known
    input_sum = output_sum = 0.0
    inputs, outputs, totals = [], [], []
    index = 0
    for t in times:
        while index < len(events) and events[index]["t"] <= t:
            event = events[index]
            input_sum += event["reported_input_tokens"]
            output_sum += event["reported_output_tokens"]
            input_known = input_known and not event["unknown_input_attempts"]
            output_known = output_known and not event["unknown_output_attempts"]
            index += 1
        inputs.append(input_sum if input_known else None)
        outputs.append(output_sum if output_known else None)
        totals.append(input_sum + output_sum if input_known and output_known else None)
    return {"times": times, "input_tokens": inputs, "output_tokens": outputs,
            "total_tokens": totals,
            "complete": bool(timeline["n"]) and all(value is not None for value in totals)}
