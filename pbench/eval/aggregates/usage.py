from __future__ import annotations

"""Cross-run aggregation for token usage and latency."""

import math
from collections.abc import Sequence
from typing import Any

from pbench.eval.runlog import RunLog


def summarize_usage(logs: Sequence[RunLog]) -> dict[str, Any]:
    """Summarize token and time costs independently of task progress."""
    prompt_totals = [log.usage.prompt_tokens for log in logs
                     if log.usage.prompt_tokens is not None]
    completion_totals = [log.usage.completion_tokens for log in logs
                         if log.usage.completion_tokens is not None]
    cached_totals = [
        log.usage.cached_tokens for log in logs
        if log.usage.cached_tokens is not None
    ]
    reasoning_totals = [
        log.usage.reasoning_tokens for log in logs
        if log.usage.reasoning_tokens is not None
    ]
    api_seconds = [log.model_api_seconds for log in logs
                   if log.model_api_seconds is not None]
    wall_seconds = [log.wall_elapsed_seconds for log in logs
                    if log.wall_elapsed_seconds is not None]
    latencies = [seconds for log in logs
                 for seconds in log.usage.api_seconds]
    response_times = [log.model_response_seconds for log in logs]
    recovery_times = [log.model_request_recovery_seconds for log in logs]
    detail_keys = sorted({key for log in logs
                          for key in log.usage.reported_cost_details})

    summary: dict[str, Any] = {
        "n": len(logs),
        "input_usage": _token_coverage(logs, "missing_prompt_usage_calls"),
        "output_usage": _token_coverage(logs, "missing_completion_usage_calls"),
        "input_tokens_total": _complete_total(logs, "prompt_tokens"),
        "output_tokens_total": _complete_total(logs, "completion_tokens"),
        "reported_input_tokens": sum(log.usage.reported_prompt_tokens for log in logs),
        "reported_output_tokens": sum(log.usage.reported_completion_tokens for log in logs),
        "reported_cached_tokens": sum(log.usage.reported_cached_tokens for log in logs),
        "reported_reasoning_tokens": sum(log.usage.reported_reasoning_tokens for log in logs),
        "cached_usage": _reporting_coverage(logs, "cached_reported_calls"),
        "reasoning_usage": _reporting_coverage(logs, "reasoning_reported_calls"),
        "cache_write_tokens_total": _complete_total(logs, "cache_write_tokens"),
        "reported_cache_write_tokens": sum(
            log.usage.reported_cache_write_tokens for log in logs),
        "cache_write_tokens_per_run": _distribution([
            log.usage.cache_write_tokens for log in logs
            if log.usage.cache_write_tokens is not None]),
        "cache_write_usage": _reporting_coverage(logs, "cache_write_reported_calls"),
        "cost_usd_total": _complete_total(logs, "cost_usd"),
        "reported_cost_usd": sum(log.usage.reported_cost_usd for log in logs),
        "reported_failed_cost_usd": sum(log.usage.reported_failed_cost_usd for log in logs),
        "cost_usd_per_run": _distribution([
            log.usage.cost_usd for log in logs if log.usage.cost_usd is not None]),
        "cost_usage": _reporting_coverage(logs, "cost_reported_calls"),
        # These components overlap with usage.cost; never add them to it.
        "cost_details": {
            key: _cost_detail_summary(logs, key) for key in detail_keys
        },
        "calls_per_run": _distribution(
            [float(log.usage.calls) for log in logs]),
        "prompt_tokens_per_run": _distribution(prompt_totals),
        "cached_tokens_per_run": (
            _distribution(cached_totals) if cached_totals else None),
        "completion_tokens_per_run": _distribution(completion_totals),
        "reasoning_tokens_per_run": (
            _distribution(reasoning_totals) if reasoning_totals else None),
        "cached_fraction": (
            None if len(prompt_totals) != len(logs) or len(cached_totals) != len(logs) or not sum(prompt_totals)
            else sum(cached_totals) / sum(prompt_totals)),
        "reasoning_fraction": (
            None if len(completion_totals) != len(logs) or len(reasoning_totals) != len(logs) or not sum(completion_totals)
            else sum(reasoning_totals) / sum(completion_totals)),
        "api_seconds_per_run": _distribution(api_seconds),
        "model_response_seconds_total": _known_time_total(response_times),
        "model_response_seconds_per_run": _distribution([v for v in response_times if v is not None]),
        "model_request_recovery_seconds_total": _known_time_total(recovery_times),
        "model_request_recovery_seconds_per_run": _distribution([v for v in recovery_times if v is not None]),
        "model_time_coverage": {
            "runs": len(logs),
            "response_timed_runs": sum(v is not None for v in response_times),
            "request_recovery_timed_runs": sum(v is not None for v in recovery_times),
            "response_calls": sum(log.usage.calls for log in logs),
            "timed_response_calls": len(latencies),
        },
        "wall_seconds_per_run": _distribution(wall_seconds),
        "decision_latency_seconds": {
            "n": len(latencies),
            "p50": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
        },
    }
    return summary


def _known_time_total(values: Sequence[float | None]) -> float | None:
    return None if not values or any(v is None for v in values) else sum(values)


def _token_coverage(logs: Sequence[RunLog], missing_field: str) -> dict[str, Any]:
    calls = sum(log.usage.calls for log in logs)
    missing = sum(getattr(log.usage, missing_field) for log in logs)
    return {"completed_calls": calls, "reported_calls": calls - missing,
            "missing_calls": missing,
            "reported_fraction": (calls - missing) / calls if calls else None}


def _reporting_coverage(logs: Sequence[RunLog], field: str) -> dict[str, Any]:
    calls = sum(log.usage.calls for log in logs)
    reported = sum(getattr(log.usage, field) for log in logs)
    return {
        "completed_calls": calls,
        "reported_calls": reported,
        "missing_calls": calls - reported,
        "reported_fraction": reported / calls if calls else None,
        "trace_complete_runs": sum(log.usage.trace_complete for log in logs),
        "failed_attempts_with_unknown_usage": sum(
            log.usage.failed_attempts for log in logs),
        "unrecorded_response_count": sum(
            log.usage.unrecorded_response_count for log in logs),
    }


def _cost_detail_summary(logs: Sequence[RunLog], key: str) -> dict[str, Any]:
    values = [log.usage.cost_details.get(key) for log in logs]
    calls = sum(log.usage.calls for log in logs)
    reported_calls = sum(log.usage.cost_details_reported_calls.get(key, 0)
                         for log in logs)
    return {
        "total_usd": (sum(values) if values
                      and all(value is not None for value in values) else None),
        "reported_usd": sum(log.usage.reported_cost_details.get(key, 0.0)
                            for log in logs),
        "reported_calls": reported_calls,
        "reported_fraction": reported_calls / calls if calls else None,
    }


def _complete_total(logs: Sequence[RunLog], field: str) -> float | None:
    values = [getattr(log.usage, field) for log in logs]
    if not values or any(value is None for value in values):
        return None
    return sum(values)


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


def _percentile(values: Sequence[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    index = min(
        len(ordered) - 1,
        int(math.ceil(fraction * len(ordered))) - 1,
    )
    return ordered[max(0, index)]
