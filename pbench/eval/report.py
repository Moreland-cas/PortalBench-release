"""Portable HTML reports built from the canonical offline evaluation records."""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import quote
import os
import tempfile

from pbench.eval.aggregates.progress import current_progress_at
from pbench.eval.aggregates.tokens import cumulative_token_curve
from pbench.eval.types import RunEvaluation
from pbench.eval.runlog import RunLog, load_run_log
from pbench.eval.html_report import build_eval_html
from pbench.eval.report_charts import behavior_map_charts, family_charts, map_charts, resource_charts, run_behavior_charts
from pbench.eval.report_schema import apply_report_schema, read_timing_snapshot


MODEL_TIME_NOTE = (
    "Completed-response time includes network/queue/generation latency and invalid JSON/actions, "
    "but excludes failed requests and backoff. Requests + recovery measures the full agent inference "
    "envelope, including retries, waits and local request/parsing overhead. The latter includes the "
    "former: do not add them. Suite totals sum selected runs, not parallel elapsed time."
)


def _chart(title: str, rows: list[dict], fields: Sequence[str], *,
           x_key: str = "t", x_label: str = "game time (s)",
           y_label: str = "progress", step: bool = True,
           note: str = "") -> dict[str, Any]:
    colors = ["var(--blue)", "var(--amber)", "var(--violet)"]
    return {"title": title, "rows": rows,
            "series": [{"key": key, "label": key.replace("_", " "), "color": color}
                       for key, color in zip(fields, colors)],
            "options": {"xKey": x_key, "xLabel": x_label, "yLabel": y_label,
                        "step": step, "yMin": 0,
                        **({"yMax": 1} if y_label == "progress" else {})},
            "note": note}


def _summary_charts(summary: dict[str, Any]) -> dict[str, list[dict]]:
    charts: dict[str, list[dict]] = {}
    for family, axis, label in (("progress", "times", "game time (s)"),
                                ("call_progress", "calls", "completed model returns")):
        curve = summary.get(family, {}).get("curve", {})
        if curve:
            rows = [{"t": t, "progress": value}
                    for t, value in zip(curve.get(axis, []), curve.get("mean", []))]
            charts[family] = [_chart(f"Progress by {label}", rows, ["progress"],
                                     x_label=label,
                                     note="Milestone-weighted; missing values remain unknown. "
                                          "The endpoint is the common configured budget. "
                                          "Suite time plots use the evaluator sampling grid.")]
    timeline = summary.get("usage", {}).get("token_timeline")
    if timeline:
        curve = cumulative_token_curve(timeline)
        rows = [{"t": t, **{key: curve[key][i] for key in
                            ("input_tokens", "output_tokens", "total_tokens")}}
                for i, t in enumerate(curve["times"])]
        charts["usage"] = [_chart("Cumulative tokens", rows,
                                  ["input_tokens", "output_tokens", "total_tokens"],
                                  y_label="tokens",
                                  note="Input includes cached input; output includes reasoning. "
                                       "Unknown usage interrupts the corresponding curve.")]
        charts["usage"][0]["collapsed"] = True
    for name, additions in family_charts(summary).items():
        charts.setdefault(name, []).extend(additions)
    return charts


def run_report_payload(
    run: RunEvaluation, *, run_logs: Mapping[Path, RunLog | None] | None = None,
) -> dict[str, Any]:
    """Include session metrics and matching model telemetry, without raw prompts."""
    from pbench.eval.evaluate_multiple import summarize_evaluations
    from pbench.eval.evaluate_one import evaluation_payload
    from pbench.eval.aggregates.budget import run_budget

    directory = run.session_path.parent.resolve()
    if run_logs is None:
        run_logs = {directory: load_run_log(directory)}
    summary = summarize_evaluations([run], expected_map_runs=1, run_logs=run_logs)
    payload = deepcopy(evaluation_payload(run))
    charts = _summary_charts(summary)
    notes = ["Standalone report · no server or internet connection required. "
             "Unknown values are shown as unavailable, never as zero.", MODEL_TIME_NOTE]
    if run.records.get("run", {}).get("metadata", {}).get("map_spec_source") == "repository":
        notes.append("Map annotations come from the current repository. Re-evaluated scores "
                     "may differ from historical scores when annotations have changed.")
    integrity = summary["integrity"]
    if integrity["missing_or_mismatched_run_logs"]:
        notes.append("No matching decisions.jsonl: model costs, tokens and call-axis progress "
                     "are unavailable. Human sessions can still be evaluated from events.json.")

    # Preserve exact milestone times on the single-run plot. The audit decides
    # whether a time curve is valid; never infer it from final progress alone.
    if "progress" in payload:
        progress = payload["progress"]
        curve = summary["progress"]["curve"]
        horizon = curve["times"][-1]
        points = progress.get("series", {}).get("time_curve", [])
        times = sorted({0.0, horizon, *(p["t"] for p in points if 0 <= p["t"] <= horizon)})
        known = curve["complete"] and bool(summary["progress"]["total_milestones"])
        rows = [{"t": t, "progress": current_progress_at(points, t) if known else None}
                for t in times]
        charts["progress"][0]["rows"] = rows
        charts["progress"][0]["note"] = (
            "Exact milestone times on the cumulative game clock; missing values remain unknown. "
            "Early completion keeps its final progress to the configured time limit.")

    for family in ("usage", "budget", "integrity", "call_progress", "outcome", "friction", "memory"):
        if family in summary:
            values = deepcopy(summary[family])
            # Retain sparse timeline/grid evidence, but keep large arrays out of
            # the main metric table. Charts use the canonical cumulative helper.
            diagnostics = {key: values.pop(key) for key in ("token_timeline", "curve") if key in values}
            payload[family] = {"metrics": values, "diagnostics": diagnostics}
    for family, family_charts in charts.items():
        payload.setdefault(family, {})["charts"] = family_charts
    log = run_logs[directory]
    if log is not None and log.map_id in (None, run.map_id):
        payload["budget"] = {"metrics": run_budget(log)}

    for family, additions in run_behavior_charts(payload).items():
        payload.setdefault(family, {})["charts"] = additions
    payload["_report"] = {"kind": "run", "notes": notes}
    payload["resources"] = {"charts": resource_charts(summary)}
    return apply_report_schema(payload)


def suite_report_payload(payload: dict[str, Any], run_links: list[dict]) -> dict[str, Any]:
    """Present exactly the persisted summary; no new aggregation formulas."""
    summary = payload["summary"]
    charts = _summary_charts(summary)
    result: dict[str, Any] = {"run_id": payload["id"], "_report": {
        "kind": "suite", "notes": [
            "Standalone suite report · charts and data are embedded in this file.",
            ("The first valid attempt per planned map is included, matching the saved evaluation. "
             if "selection" in payload else
             "Only the latest run per map is included, matching results.json. ") +
            "Individual reports are in the adjacent reports folder.",
            "Progress pools milestone numerators and denominators. Unknown values remain "
            "unavailable; inspect integrity and usage coverage before comparing results.", MODEL_TIME_NOTE]}}
    for family, values in summary.items():
        metrics = deepcopy(values)
        diagnostics = {key: metrics.pop(key) for key in ("curve", "token_timeline") if key in metrics}
        result[family] = {"metrics": metrics, "diagnostics": diagnostics,
                          "charts": charts.get(family, [])}
    result["runs"] = {"series": {"map_runs": run_links}}
    result["_report"]["snapshot_at"] = payload.get("snapshot_at")
    result["_report"]["model_name"] = payload.get("experiment", {}).get("agent", {}).get("settings", {}).get("model", {}).get("name")
    result["resources"] = {"charts": [*resource_charts(summary), *map_charts(payload.get("runs", []))]}
    for family, additions in behavior_map_charts(payload.get("runs", [])).items():
        result.setdefault(family, {}).setdefault("charts", []).extend(additions)
    if payload.get("partial"):
        coverage = payload["coverage"]
        result["_report"]["partial"] = True
        result["_report"]["notes"] = [
            f"PARTIAL SNAPSHOT — {coverage['valid']}/{coverage['planned']} planned maps valid. "
            f"Snapshot: {payload['snapshot_at']}. Lifecycle: {coverage.get('lifecycle')}. "
            "Scores describe only selected valid maps; unfinished attempts are excluded. "
            "This is not the complete batch score. Files: partial-results.json and partial-reports/."]
        result["coverage"] = {"metrics": coverage}
    if payload.get("attempt_usage"):
        result["attempt_usage"] = {"metrics": payload["attempt_usage"]}
    if summary.get('costs'):
        result['_report']['notes'].append(
            'Benchmark cost includes selected valid attempts, including budget-exhausted failures '
            'and request retries within those attempts. Retry overhead covers discarded attempts. '
            'Pending costs are not yet classified. Reported charges are subtotals; '
            'unknown failed-request usage is not zero. Server/GPU costs are excluded.')
    return apply_report_schema(result, timing=payload.get("timing"), rows=payload.get("runs", []))


def write_html_report(path: str | Path, payload: dict[str, Any]) -> Path:
    """Atomically replace a derived report, retaining an old file on failure."""
    path = Path(path)
    html = build_eval_html(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".tmp",
                                         dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(html)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def write_run_report(
    run: RunEvaluation, path: str | Path | None = None, *,
    run_logs: Mapping[Path, RunLog | None] | None = None,
) -> Path:
    return write_html_report(path or run.session_path.parent / "evaluation.html",
                             run_report_payload(run, run_logs=run_logs))


def write_suite_reports(
    suite_dir: Path, runs: Sequence[RunEvaluation], payload: dict[str, Any], *,
    run_logs: Mapping[Path, RunLog | None] | None = None,
) -> Path:
    """Save one portable overview and one standalone file per selected map-run."""
    links = []
    for i, (run, row) in enumerate(zip(runs, payload["runs"], strict=True), start=1):
        relative = Path("partial-reports" if payload.get("partial") else "reports") / f"{i:03d}-{run.session_path.parent.name}.html"
        write_run_report(run, suite_dir / relative, run_logs=run_logs)
        links.append({"map": run.map_id, "run_id": run.run_id,
                      "status": row.get("status"), "progress": row.get("progress_raw"),
                      "completed": row.get("completed"), "model_calls": row.get("model_calls"),
                      "input_tokens": row.get("prompt_tokens"), "output_tokens": row.get("completion_tokens"),
                      "cost_usd": row.get("cost_usd"),
                      "report_href": quote(relative.as_posix(), safe="/")})
    # Timing is a presentation snapshot, separate from the scoring cohort.
    # evaluate_batch normally persists it; direct API callers can supply it too.
    if "timing" not in payload and (suite_dir / "timing.json").is_file():
        payload = {**payload, "timing": read_timing_snapshot(suite_dir / "timing.json", payload["id"])}
    return write_html_report(suite_dir / ("partial-report.html" if payload.get("partial") else "report.html"),
                             suite_report_payload(payload, links))
