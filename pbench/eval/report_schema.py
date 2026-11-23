"""Shared report taxonomy and overview semantics, independent of HTML rendering.

The persisted evaluator summary remains unchanged. Presentation separates task,
resource and agent behavior metrics from service/environment/data diagnostics.
Protocol errors are agent behavior, not automatically environment bugs.
"""
from __future__ import annotations

from copy import deepcopy
from math import isfinite
import json
from pathlib import Path
from pbench.eval.aggregates.budget import INFRASTRUCTURE_STATUSES
from pbench.eval.report_charts import chart


CATEGORIES = [
    {"id": "performance", "title": "Task performance", "families": ["progress", "call_progress", "task", "outcome"]},
    {"id": "resources", "title": "Time, tokens & cost", "families": ["resources", "time", "usage", "costs", "budget"]},
    {"id": "behavior", "title": "Agent behavior", "families": ["information", "effort", "penalty", "memory", "friction"]},
    {"id": "maps", "title": "Individual maps", "families": ["runs"]},
    {"id": "diagnostics", "title": "Environment, service & data diagnostics", "families": ["service_health", "integrity", "coverage", "attempt_usage", "run"], "collapsed": True},
]


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0


def read_timing_snapshot(path: Path, batch_id: str) -> dict | None:
    """Optional runtime telemetry must not prevent publishing valid scores."""
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"timing_error": f"Cannot read optional timing snapshot: {type(exc).__name__}"}
    if not isinstance(value, dict) or value.get("suite") != batch_id:
        return {"timing_error": "Timing snapshot batch identity does not match"}
    return value


def timing_metrics(timing: dict | None, rows: list[dict]) -> dict:
    timing = timing or {}
    elapsed = timing.get("cumulative_execution_wall_seconds")
    source = "cumulative_execution_wall_seconds"
    # Legacy total_wall_seconds describes only the latest invocation. Recover a
    # cumulative total only when every invocation carries an explicit duration.
    if "cumulative_execution_wall_seconds" not in timing:
        invocations = timing.get("invocations", [])
        if invocations and all(_number(item.get("total_wall_seconds")) for item in invocations):
            elapsed = sum(item["total_wall_seconds"] for item in invocations)
            source = "sum_of_recorded_invocations"
    walls = [row.get("wall_s") for row in rows]
    return {"batch_execution_wall_seconds": elapsed if _number(elapsed) else None,
            "batch_time_source": source, "elapsed_including_gaps_seconds": timing.get("elapsed_since_first_start_seconds"),
            "selected_map_wall_seconds": sum(walls) if walls and all(_number(v) for v in walls) else None,
            "timing_updated_at": timing.get("timing_updated_at"),
            "timing_error": timing.get("timing_error"),
            "note": "Batch execution sums invocation durations, excluding idle gaps and including retries. "
                    "Selected-map wall time sums parallel runs and is not elapsed batch time."}


def apply_report_schema(report: dict, *, timing: dict | None = None, rows: list[dict] | None = None) -> dict:
    """Classify a presentation payload without changing canonical evaluations."""
    report = deepcopy(report)
    rows = rows or []
    categories = deepcopy(CATEGORIES)
    category_by_family = {family: category["id"] for category in categories for family in category["families"]}
    health = report.setdefault("service_health", {"metrics": {}})["metrics"]
    friction = report.get("friction", {}).get("metrics", {})
    if "transport_failed_decisions" in friction:
        health["transport_failed_decisions"] = friction.pop("transport_failed_decisions")
    outcome = report.get("outcome", {}).get("metrics", {})
    for field in ("agent_error_phases", "agent_error_types", "model_service_error_categories"):
        if field in outcome:
            health[field] = outcome.pop(field)
    for field in ("status_counts", "status_rate"):
        if field in outcome:
            failures = {key: value for key, value in outcome[field].items() if key in INFRASTRUCTURE_STATUSES}
            if failures:
                health[f"infrastructure_{field}"] = failures
                outcome[field] = {key: value for key, value in outcome[field].items() if key not in INFRASTRUCTURE_STATUSES}
    usage = report.get("usage", {}).get("metrics", {})
    costs = report.get("costs", {}).get("metrics", {})
    actual = costs.get("actual_spend")
    attempts = report.get("attempt_usage", {}).get("metrics", {})
    if actual:
        reported, exact = actual.get("reported_cost_usd"), actual.get("cost_usd_total")
        cost_scope = "All recorded attempts, including retries"
        failed = actual.get("failed_attempts_with_unknown_usage")
    elif attempts:
        parts = [attempts[key] for key in ("selected", "nonselected") if attempts.get(key)]
        values = [part.get("reported_cost_usd") for part in parts]
        reported = sum(values) if values and all(_number(value) for value in values) else None
        totals = [part.get("cost_usd_total") for part in parts]
        exact = sum(totals) if totals and all(_number(value) for value in totals) else None
        failed = sum(part.get("failed_attempts_with_unknown_usage", 0) for part in parts)
        cost_scope = "All recorded attempts, including retries"
    else:
        reported, exact = usage.get("reported_cost_usd"), usage.get("cost_usd_total")
        failed = usage.get("cost_usage", {}).get("failed_attempts_with_unknown_usage")
        cost_scope = "Selected map runs; discarded attempts unavailable"
    health["failed_requests_with_unknown_usage"] = failed
    health["input_usage_coverage"] = deepcopy(usage.get("input_usage"))
    health["output_usage_coverage"] = deepcopy(usage.get("output_usage"))
    if report.get("_report", {}).get("kind") == "suite":
        time = timing_metrics(timing, rows)
    else:
        distribution = usage.get("wall_seconds_per_run") or {}
        time = {"selected_map_wall_seconds": distribution.get("mean"),
                "note": "Wall time of this run, including model requests and environment work."}
    report["time"] = {"metrics": time}
    if time.get("timing_error"):
        health["timing_error"] = time.pop("timing_error")
    api_values = [row.get("api_s") for row in rows]
    api_total = usage.get("model_response_seconds_total")
    if api_total is None and api_values and all(_number(v) for v in api_values):
        api_total = sum(api_values)
    time_rows = [{"label": "Selected maps · wall time sum", "seconds": time.get("selected_map_wall_seconds")},
                 {"label": "Completed-response time (s)", "seconds": api_total},
                 {"label": "Requests + recovery incl. retries (s)", "seconds": usage.get("model_request_recovery_seconds_total")}]
    if any(_number(row["seconds"]) for row in time_rows):
        report["time"]["charts"] = [chart("Selected-run time accounting", time_rows, ["seconds"],
            kind="bar", ylabel="Seconds", note="These times overlap: do not add the bars. "
            "Completed-response latency excludes failed requests/backoff; requests + recovery includes them. "
            "Parallel map times are summed, separately from the batch elapsed time above.")]
    if costs:
        cost_rows = [{"label": label, "reported_usd": costs.get(key, {}).get("reported_cost_usd")}
                     for key, label in (("benchmark", "Benchmark attempts"),
                                        ("retry_overhead", "Discarded attempts"), ("pending", "Pending attempts"))]
        report["costs"]["charts"] = [chart("Reported API spending", cost_rows, ["reported_usd"],
            kind="bar", ylabel="USD", note="Disjoint attempt categories. Unknown charges are excluded.")]
    task = report.get("task", {}).get("metrics", {})
    progress = report.get("progress", {}).get("metrics", {})
    report.setdefault("_report", {}).update(
        schema_version=2, categories=categories,
        overview={"reported_cost_usd": reported, "exact_cost_usd": exact,
                  "cost_incomplete": exact is None, "cost_scope": cost_scope,
                  "failed_requests_with_unknown_usage": failed,
                  "batch_wall_seconds": time.get("batch_execution_wall_seconds"),
                  "selected_map_wall_seconds": time.get("selected_map_wall_seconds"),
                  "success_rate": task.get("success_rate", task.get("success")),
                  "final_progress": progress.get("final_progress", progress.get("max_normalized"))})
    for name, value in report.items():
        if name != "_report" and isinstance(value, dict):
            value["category"] = category_by_family.get(name, "diagnostics")
    return report
