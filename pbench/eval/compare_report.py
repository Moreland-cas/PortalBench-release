"""Offline multi-batch overlays built from validated saved evaluation snapshots.

Every series keeps its own coordinates. No interpolation, map intersection,
missing-usage imputation, or model calls are performed by this report builder.
"""
from __future__ import annotations

import json
from pathlib import Path

from pbench.eval.report import _summary_charts, suite_report_payload, write_html_report
from pbench.eval.report_charts import family_charts, resource_charts
from pbench.eval.report_schema import read_timing_snapshot


def _snapshot_in(directory: Path, *, allow_partial: bool) -> Path | None:
    full = directory / "results.json"
    partial = directory / "partial-results.json"
    if full.is_file():
        return full
    if partial.is_file():
        if not allow_partial:
            raise ValueError(f"Partial snapshot requires --allow-partial: {partial}")
        return partial
    return None


def resolve_snapshot(value: str, results_root: Path, *, allow_partial: bool = False,
                     archive_root: Path | None = None) -> Path:
    """Resolve IDs from the normal registry, then the documented local archives.

    Explicit paths never fall back to an unrelated copy. Multiple different
    archived snapshots of one ID require an explicit path instead of guessing.
    """
    path = Path(value)
    if path.is_file():
        return path
    if path.is_dir():
        found = _snapshot_in(path, allow_partial=allow_partial)
        if found:
            return found
        raise ValueError(f"Evaluate the batch first; no saved result in {path}")
    if path.name != value or value in {".", ".."}:
        raise ValueError(f"Snapshot path not found: {value}")
    found = _snapshot_in(results_root / value, allow_partial=allow_partial)
    if found:
        return found
    archive_root = archive_root or Path.cwd() / "artifacts"
    matches = []
    for pattern in (f"*/results/{value}/results.json", f"*/results/{value}/partial-results.json",
                    "*/row*/results.json", "*/row*/partial-results.json"):
        for candidate in archive_root.glob(pattern):
            saved = json.loads(candidate.read_text(encoding="utf-8"))
            if saved.get("id") == value:
                matches.append(candidate)
    # Prefer a complete archived result to a partial snapshot of the same ID.
    full = [candidate for candidate in matches if candidate.name == "results.json"]
    matches = full or matches
    if not matches:
        raise ValueError(f"No saved evaluation for batch {value}; evaluate it first or pass its snapshot path")
    unique = {candidate.read_bytes() for candidate in matches}
    if len(unique) != 1:
        raise ValueError(f"Multiple different snapshots for {value}; pass an explicit JSON path")
    if not allow_partial and matches[0].name == "partial-results.json":
        raise ValueError(f"Partial snapshot requires --allow-partial: {value}")
    return sorted(matches)[0]


def _cohort(saved: dict) -> dict:
    rows = saved.get("runs", [])
    if not rows or saved.get("summary", {}).get("integrity", {}).get("complete") is not True:
        raise ValueError(f"No fully audited selected maps in {saved.get('id')}")
    maps = {}
    for row in rows:
        identity = row.get("map")
        provenance = row.get("provenance", {})
        total = row.get("progress_total")
        if not identity or identity in maps or not isinstance(total, (int, float)) or total <= 0:
            raise ValueError(f"Missing/duplicate map identity or progress denominator: {saved.get('id')}")
        maps[identity] = {"progress_total": total,
                          "progress_semantics": row.get("progress_semantics"),
                          "benchmark_profile": provenance.get("benchmark_profile"),
                          "agent_protocol_version": provenance.get("agent_protocol_version")}
    return maps


def comparison_payload(snapshots: list[dict], *, allow_partial: bool = False) -> dict:
    if len(snapshots) < 2:
        raise ValueError("A comparison needs at least two distinct batch IDs")
    ids = [saved["id"] for saved in snapshots]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate batch IDs are not independent comparison arms")
    cohorts = [_cohort(saved) for saved in snapshots]
    if any(cohort != cohorts[0] for cohort in cohorts[1:]):
        raise ValueError("Selected map sets/progress denominators or protocol differ; use matching snapshots")
    scoring = [(saved.get("schema_version"),
                saved.get("summary", {}).get("progress", {}).get("aggregation")) for saved in snapshots]
    if any(not identity[1] for identity in scoring) or any(identity != scoring[0] for identity in scoring[1:]):
        raise ValueError("Evaluation versions differ or are unknown; evaluate with the same scoring version")
    clocks = [saved.get("experiment", {}).get("run", {}).get("count_agent_time") for saved in snapshots]
    if clocks[0] is None or any(clock != clocks[0] for clock in clocks[1:]):
        raise ValueError("Time-counting semantics differ or are unknown")
    catalog = []
    for saved in snapshots:
        if (saved.get("partial") or not saved.get("complete")) and not allow_partial:
            raise ValueError(f"Partial snapshot requires --allow-partial: {saved['id']}")
        report = suite_report_payload(saved, [])
        agent = saved.get("experiment", {}).get("agent", {})
        model = agent.get("settings", {}).get("model", {})
        run = saved.get("experiment", {}).get("run", {})
        observation = saved.get("experiment", {}).get("environment", {}).get("observation", {})
        track = "solution" if observation.get("solution_plan") else "layout" if observation.get("layout_3d") else "main"
        if track == "solution" and not run.get("grounded_control", True):
            track = "solution_ego"
        curves = {}
        summary_charts = _summary_charts(saved["summary"])
        for chart in summary_charts.get("progress", []):
            curves["progress_time"] = {**chart, "field": "progress"}
        calls = summary_charts.get("call_progress", [])
        if calls:
            curves["progress_calls"] = {**calls[0], "field": "progress"}
        for chart in resource_charts(saved["summary"]):
            x = chart["options"]["xKey"]
            if x == "reported_tokens":
                curves["progress_tokens"] = {**chart, "field": "progress"}
            elif x == "reported_cost_usd":
                curves["progress_cost"] = {**chart, "field": "progress"}
            elif chart["series"][0]["key"] == "input_tokens":
                curves["tokens_time"] = {**chart, "field": "reported_tokens"}
            elif chart["series"][0]["key"] == "reported_cost_usd":
                curves["cost_time"] = {**chart, "field": "reported_cost_usd"}
        catalog.append({"id": saved["id"], "alias": saved.get("alias"), "model": model.get("name") or saved["id"],
                        "track": track, "effort": model.get("reasoning_effort"),
                        "budget_seconds": run.get("time_limit_seconds"), "budget_interactions": run.get("max_interactions"),
                        "partial": bool(saved.get("partial") or not saved.get("complete")),
                        "valid_maps": len(saved["runs"]), "planned_maps": saved.get("coverage", {}).get("planned", len(saved["runs"])),
                        "snapshot_at": saved.get("snapshot_at"), "overview": report["_report"]["overview"],
                        "behavior_charts": {name: charts for name, charts in family_charts(saved["summary"]).items()
                                            if name in ("information", "effort", "penalty", "memory")},
                        "memory_coverage": {key: saved["summary"].get("memory", {}).get(key)
                                            for key in ("n", "n_enabled", "budget_chars", "budget_images")},
                        "service_health": report.get("service_health", {}).get("metrics", {}), "curves": curves})
    return {"run_id": "batch-comparison", "_report": {"kind": "comparison", "schema_version": 2,
        "categories": [
            {"id": "performance", "title": "Performance comparison", "families": ["comparison_performance"]},
            {"id": "resources", "title": "Resource comparison", "families": ["comparison_resources"]},
            {"id": "behavior", "title": "Agent behavior comparison", "families": ["comparison_information", "comparison_effort", "comparison_penalty", "comparison_memory"]},
            {"id": "diagnostics", "title": "Comparison details & diagnostics", "families": ["comparison_details"], "collapsed": True}],
        "comparison": {"batches": catalog, "maps": sorted(cohorts[0]), "scoring": scoring[0]},
        "notes": ["Descriptive overlays of the same audited map cohort. No significance test is implied.",
                  "Each curve retains its own coordinates and horizon; no extrapolation or interpolation between batches.",
                  "Token and cost coordinates are reported subtotals and may omit unknown usage. Resource totals sum the selected maps.",
                  "The ID selector filters batches embedded in this offline report. Generate another report to load additional IDs."]}}


def write_comparison_report(values: list[str], *, results_root: Path, output: Path,
                            allow_partial: bool = False, archive_root: Path | None = None) -> Path:
    if output.suffix.lower() != ".html":
        raise ValueError("Comparison output must be an .html file")
    paths = [resolve_snapshot(value, results_root, allow_partial=allow_partial, archive_root=archive_root) for value in values]
    snapshots = []
    for path in paths:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if "timing" not in saved:
            saved["timing"] = read_timing_snapshot(path.parent / "timing.json", saved["id"])
        snapshots.append(saved)
    return write_html_report(output, comparison_payload(snapshots, allow_partial=allow_partial))
