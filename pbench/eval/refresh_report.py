"""Refresh portable HTML from saved evaluations without rescoring or raw data.

Usage: python -m pbench.eval.refresh_report path/to/partial-results.json
Existing individual HTML files provide their original evaluated run payloads.
No model calls, canonical result changes, or inferred historical measurements.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re

from pbench.eval.report import suite_report_payload, write_html_report
from pbench.eval.report_charts import family_charts, resource_charts, run_behavior_charts
from pbench.eval.report_schema import apply_report_schema, read_timing_snapshot


def embedded_payload(path: Path) -> dict:
    match = re.search(r'<script id="payload" type="application/json">(.*?)</script>',
                      path.read_text(encoding="utf-8"), re.S)
    if not match:
        raise ValueError(f"No embedded evaluation data: {path}")
    return json.loads(match[1])


def refresh_report(result_path: Path, *, comparison_report: Path | None = None) -> Path:
    result_path = Path(result_path)
    saved = json.loads(result_path.read_text(encoding="utf-8"))
    directory = result_path.parent
    partial = saved.get("partial", False)
    overview = directory / ("partial-report.html" if partial else "report.html")
    previous = embedded_payload(overview)
    links = previous.get("runs", {}).get("series", {}).get("map_runs", [])
    # Snapshot cohort identity must agree with the reports being refreshed.
    if previous.get("run_id") != saved["id"] or len(links) != len(saved["runs"]):
        raise ValueError("Existing HTML does not match the saved evaluation cohort")
    from urllib.parse import unquote
    updates = []
    for row, link in zip(saved["runs"], links, strict=True):
        if row.get("map") != link.get("map") or row.get("run_id") != link.get("run_id"):
            raise ValueError("Map/run identity differs from the saved evaluation")
        report_path = (directory / unquote(link["report_href"])).resolve()
        if directory.resolve() not in report_path.parents:
            raise ValueError("Individual report must be inside the batch directory")
        run = embedded_payload(report_path)
        if run.get("run_id") != row.get("run_id"):
            raise ValueError("Individual report run identity mismatch")
        summary = {name: {**record.get("metrics", {}), **record.get("diagnostics", {})}
                   for name, record in run.items() if name != "_report" and isinstance(record, dict)}
        # The standalone progress chart preserves exact event timestamps.
        charts = run.get("progress", {}).get("charts", [])
        if charts:
            coords = charts[0]["rows"]
            summary.setdefault("progress", {})["curve"] = {
                "times": [point["t"] for point in coords],
                "mean": [point["progress"] for point in coords],
                "complete": bool(coords) and all(point["progress"] is not None for point in coords)}
        run["resources"] = {"charts": resource_charts(summary)}
        for name, additions in family_charts(summary).items():
            if not run.setdefault(name, {}).get("charts"):
                run[name]["charts"] = additions
        for name, additions in run_behavior_charts(run).items():
            run.setdefault(name, {})["charts"] = additions
        for item in run.get("usage", {}).get("charts", []):
            item["collapsed"] = True
        updates.append((report_path, apply_report_schema(run)))
    timing_path = directory / "timing.json"
    if "timing" not in saved and timing_path.is_file():
        saved = {**saved, "timing": read_timing_snapshot(timing_path, saved["id"])}
    payload = suite_report_payload(saved, links)
    if comparison_report is not None:
        catalog = embedded_payload(comparison_report).get("_report", {}).get("comparison", {}).get("batches", [])
        if saved["id"] not in {batch["id"] for batch in catalog}:
            raise ValueError("Comparison report does not include this batch")
        from urllib.parse import quote
        relative = Path(os.path.relpath(comparison_report.resolve(), directory.resolve())).as_posix()
        payload["_report"]["comparison_href"] = quote(relative, safe="/")
    elif previous.get("_report", {}).get("comparison_href"):
        payload["_report"]["comparison_href"] = previous["_report"]["comparison_href"]
    for path, run in updates:
        write_html_report(path, run)
    return write_html_report(overview, payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--comparison-report", type=Path, help="Add a sidebar link to a comparison HTML containing this batch")
    args = parser.parse_args()
    for result in args.results:
        print(refresh_report(result, comparison_report=args.comparison_report))


if __name__ == "__main__":
    main()
