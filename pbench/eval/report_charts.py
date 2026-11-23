"""Presentation coordinates derived from recorded evidence, never inferred prices.

Suite resource curves align runs on their own game clocks and pool resource
amounts. They are not a reconstruction of the scheduler's parallel wall clock.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Any


def chart(title, rows, fields, *, x="t", xlabel="Game time (s)",
          ylabel="Progress", kind="line", step=True, note="", chart_id=None,
          collapsed=False, **options):
    colors = ["var(--blue)", "var(--amber)", "var(--violet)"]
    return {"title": title, "rows": rows, "kind": kind, "note": note,
            "id": chart_id, "collapsed": collapsed,
            "series": [{"key": field, "label": field.replace("_", " "), "color": color}
                       for field, color in zip(fields, colors)],
            "options": {"xKey": x, "xLabel": xlabel, "yLabel": ylabel,
                        "step": step, "yMin": 0, **options}}


def resource_charts(summary: dict[str, Any]) -> list[dict]:
    """Keep missing locations unknown; distinguish reported subtotals from totals."""
    timeline = summary.get("usage", {}).get("token_timeline")
    if not timeline or not timeline.get("n"):
        return []
    coverage = timeline.get("coverage", {})
    if any(coverage.get(key) for key in ("missing_run_logs", "incomplete_trace_runs",
                                        "untimed_responses", "untimed_failed_attempts")):
        return []  # A known final amount does not establish its time coordinates.
    events = sorted(timeline.get("events", []), key=lambda event: event["t"])
    progress = summary.get("progress", {}).get("curve", {})
    horizon = timeline.get("budget_seconds")
    if horizon is None:
        horizon = max((event["t"] for event in events), default=0)
    # Include progress checkpoints so a resource plateau never loses a progress jump.
    times = sorted({0.0, horizon, *(event["t"] for event in events if 0 <= event["t"] <= horizon),
                    *(t for t in progress.get("times", []) if 0 <= t <= horizon)})
    cost_available = bool(events) and all("reported_cost_usd" in event for event in events)
    input_sum = output_sum = cost_sum = 0.0
    rows, index = [], 0
    ptimes, pvalues = progress.get("times", []), progress.get("mean", [])
    for t in times:
        while index < len(events) and events[index]["t"] <= t:
            event = events[index]
            input_sum += event["reported_input_tokens"]
            output_sum += event["reported_output_tokens"]
            cost_sum += event.get("reported_cost_usd", 0)
            index += 1
        pindex = bisect_right(ptimes, t) - 1
        value = pvalues[pindex] if pindex >= 0 and progress.get("complete") else None
        rows.append({"t": t, "input_tokens": input_sum, "output_tokens": output_sum,
                     "reported_tokens": input_sum + output_sum,
                     "reported_cost_usd": cost_sum if cost_available else None,
                     "progress": value})
    note = ("Resources are reported subtotals of selected runs, including reported failed-request usage. "
            "Unknown usage is excluded, not zero. Suite curves sum runs at the same game-clock "
            "position; this is not the batch wall clock. Progress follows the evaluator grid.")
    charts = [chart("Recorded tokens over game time", rows, ["input_tokens", "output_tokens"],
                    ylabel="Reported tokens", note=note)]
    if progress.get("complete"):
        charts.append(chart("Progress versus token expenditure", rows, ["progress"],
                            x="reported_tokens", xlabel="Reported tokens (pooled)",
                            yMax=1, note=note))
    if cost_available:
        charts.append(chart("Recorded API cost over game time", rows, ["reported_cost_usd"],
                            ylabel="Reported USD", note=note))
        if progress.get("complete"):
            charts.append(chart("Progress versus API cost", rows, ["progress"],
                                x="reported_cost_usd", xlabel="Reported API cost (USD, pooled)",
                                yMax=1, note=note))
    return charts


def map_charts(rows: list[dict]) -> list[dict]:
    """Independent map outcomes are scatter plots, not an invented trajectory."""
    points = [{"map": row.get("map"), "run_id": row.get("run_id"),
               "progress": row.get("progress_max"), "completed": row.get("completed"),
               "wall_s": row.get("wall_s"), "tokens": (
                   row["prompt_tokens"] + row["completion_tokens"]
                   if row.get("prompt_tokens") is not None and row.get("completion_tokens") is not None
                   else None),
               "cost_usd": row.get("reported_cost_usd", row.get("cost_usd"))}
              for row in rows]
    result = []
    for key, label in (("wall_s", "Wall time per map (s)"), ("tokens", "Total tokens per map"),
                       ("cost_usd", "Reported API cost per map (USD)")):
        if not any(point[key] is not None and point["progress"] is not None for point in points):
            continue
        result.append(chart(f"Map outcomes by {label.lower()}", points, ["progress"],
                            kind="scatter", x=key, xlabel=label, yMax=1,
                            note="Each dot is one selected map. Hover for identity and coordinates. "
                                 "Map difficulty varies; this is descriptive, not a causal efficiency ranking. "
                                 "Reported costs may omit unknown charges."))
    return result


def behavior_map_charts(rows: list[dict]) -> dict[str, list[dict]]:
    """Relate recorded per-map behavior to outcomes without joining maps by a line."""
    points = [{"map": row.get("map"), "completed": row.get("completed"), "progress": row.get("progress_max"),
               "seen": row.get("key_entity_seen_rate"), "trigger": row.get("key_entity_trigger_rate"),
               "path": row.get("effort", {}).get("metrics", {}).get("path_total"),
               "view": row.get("effort", {}).get("metrics", {}).get("view_total")}
              for row in rows]
    result = {}
    for family, field, label, units in (("information", "seen", "Seen coverage", "Fraction"),
                                         ("information", "trigger", "Trigger coverage", "Fraction"),
                                         ("effort", "path", "Whole-run path", "Source units"),
                                         ("effort", "view", "Whole-run view", "Degrees")):
        if not any(point[field] is not None and point["progress"] is not None for point in points):
            continue
        result.setdefault(family, []).append(chart(
            "Map progress versus " + label.lower(), points, ["progress"], chart_id="maps_" + field,
            kind="scatter", x=field, xlabel=f"{label} ({units.lower()})", yMax=1,
            note="Each dot is a selected map. Coverage is a map-local fraction, unlike pooled coverage above. "
                 "Map difficulty varies; these relationships do not establish causation. Missing evidence is not zero."))
    return result


def family_charts(summary: dict) -> dict[str, list[dict]]:
    """Small summaries use bars; ordered evolution uses lines with explicit axes."""
    result = {}
    task = summary.get("task", {})
    if task.get("n"):
        result["task"] = [chart("Completed maps", [
            {"label": "Completed", "maps": task["success_count"]},
            {"label": "Budget exhausted / not completed", "maps": task["n"] - task["success_count"]}],
            ["maps"], kind="bar", ylabel="Maps")]
    info = summary.get("information", {})
    info_rows = [{"label": label, "coverage": info.get(key), "hits": info.get(hits), "total": info.get(total),
                  **info.get("coverage", {}).get(scope, {})}
                 for label, key, hits, total, scope in (
        ("Key entities seen", "key_entity_seen_rate", "key_entity_seen_count", "key_entity_total", "seen"),
        ("Key triggers activated", "key_entity_trigger_rate", "key_entity_trigger_count", "key_trigger_total", "trigger"))]
    if any(row["coverage"] is not None for row in info_rows):
        result["information"] = [chart("Information coverage", info_rows, ["coverage"],
            chart_id="information_coverage", kind="bar", ylabel="Fraction", yMax=1,
            note="Seen entities and trigger target/output pairs are deduplicated across lives. "
                 "Rates pool hits and annotated denominators; an empty annotation set is undefined. "
                 "Seeing an entity and activating a trigger are different measures.")]
    friction = summary.get("friction", {})
    if friction:
        result["friction"] = [chart("Output protocol and grounding", [
            {"label": "Valid output envelope", "rate": friction.get("envelope_validity_rate")},
            {"label": "Rejected actions", "rate": friction.get("rejected_rate")},
            {"label": "Skipped action tail", "rate": friction.get("skipped_rate")}],
            ["rate"], kind="bar", ylabel="Fraction", yMax=1,
            note="Output validity and rejected actions describe model behavior. "
                 "Transport/service failures are shown under diagnostics. These rates have different denominators.")]
    memory = summary.get("memory", {})
    evolution = memory.get("evolution", [])
    memory_note = ("Decision-position deciles, not task progress or wall time. Each point averages "
                   "recorded post-update snapshots in that bin, weighted by updates, not maps. "
                   "Empty bins remain unknown; hover for the number of updates. "
                   "Only enabled notebooks with recorded end snapshots contribute. "
                   "This is the agent notebook, not process RAM or the full model context.")
    for field, title, units in (("mean_text_chars", "Notebook text through decisions", "Mean text characters"),
                                ("mean_image_count", "Notebook images through decisions", "Mean retained images"),
                                ("n", "Notebook update coverage through decisions", "Recorded updates per bin")):
        if evolution:
            result.setdefault("memory", []).append(chart(
                title, evolution, [field], chart_id="memory_" + field,
                x="progress", xlabel="Decision index / run decisions", ylabel=units,
                step=False, note=memory_note, collapsed=field == "n"))
    if memory:
        result.setdefault("memory", []).extend([
            chart("Final notebook budget utilization", [
                {"label": "Text capacity", "fraction": memory.get("budget_utilization_chars")},
                {"label": "Image capacity", "fraction": memory.get("budget_utilization_images")}],
                ["fraction"], chart_id="memory_utilization", kind="bar", ylabel="Fraction", yMax=1,
                note="Mean final occupancy relative to each run's own configured limit. "
                     "Only enabled notebooks with recorded end snapshots and a positive limit contribute."),
            chart("Notebook activity per enabled run", [
                {"label": "Updates", "count": (memory.get("updates_per_run") or {}).get("mean")},
                {"label": "Kept previous memory", "count": (memory.get("kept_previous_per_run") or {}).get("mean")}],
                ["count"], chart_id="memory_activity", kind="bar", ylabel="Mean per enabled run",
                note="Enabled notebooks with recorded end snapshots. Keeping previous memory does not imply a deletion."),
            chart("Notebook capacity pressure", [
                {"label": "Truncated updates", "count": memory.get("truncated_updates_total")},
                {"label": "Dropped images", "count": memory.get("dropped_images_total")}],
                ["count"], chart_id="memory_pressure", kind="bar", ylabel="Recorded total count", collapsed=True,
                note="Separate recorded capacity events across enabled notebooks; counts are not a deletion timeline."),
            chart("Notebook text length churn", [{"label": "Mean absolute length change", "chars": memory.get("churn_chars_per_update")}],
                ["chars"], chart_id="memory_churn", kind="bar", ylabel="Characters per update", collapsed=True,
                note="Mean within-run absolute difference between consecutive snapshot lengths, averaged over runs. "
                     "This is not edit distance and cannot detect rewrites of equal length.")])
    effort = summary.get("effort", {})
    conditional_note = ("Conditional on reaching each map-local rank and recording this value. "
                        "The contributing maps can change at each rank, so the mean can fall. "
                        "This is not one cumulative trajectory or an unconditional efficiency ranking. "
                        "Includes prior lives. Hover for recorded/reached counts; see milestone coverage.")
    for field, unit in (("run_path", "Source units"), ("run_view", "Degrees")):
        values = effort.get(f"{field}_to_progress", {})
        if values:
            aggregate = isinstance(next(iter(values.values())), dict)
            points = [{"rank": int(rank), **(value if aggregate else {"mean": value})}
                      for rank, value in sorted(values.items(), key=lambda item: int(item[0]))]
            result.setdefault("effort", []).append(chart(
                f"{field.replace('_', ' ').title()} at first milestone arrival", points, ["mean"],
                chart_id="effort_" + field, x="rank", xlabel="Milestone rank (map-local)",
                ylabel=unit, step=False, note=conditional_note if aggregate else
                "Recorded whole-run effort at first arrival, including previous lives. "
                "Effort spent after the last reached milestone is included only in the whole-run total."))
            if aggregate and field == "run_path":
                result["effort"].append(chart("Milestone reach and effort coverage", points,
                    ["reached_rate", "value_rate"], chart_id="effort_reach", x="rank",
                    xlabel="Milestone rank (map-local)", ylabel="Fraction of all selected maps",
                    yMax=1, step=False, note="Reach rate and valid path-value rate use all selected maps as denominator. "
                    "Maps have different numbers of milestones; ranks are map-local."))
        metric = field.removeprefix("run_")
        totals = effort.get("totals", {}).get(metric, {})
        value = totals.get("mean") if totals else effort.get(metric + "_total")
        if totals or metric + "_total" in effort:
            result.setdefault("effort", []).append(chart(
                "Whole-run " + metric + " effort", [{"label": "Mean per recorded map" if totals else "Whole run",
                "value": value, "count": totals.get("count"), "missing_runs": totals.get("missing_runs")}],
                ["value"], chart_id="effort_total_" + metric, kind="bar", ylabel=unit,
                note="Includes all lives and effort after the final reached milestone. Missing effort remains unknown; "
                     "the mean is conditional on complete effort records, not successful completion."))
    penalty = summary.get("penalty", {})
    if penalty:
        totals = penalty.get("totals", {})
        rows = [{"label": label, "count": totals.get(key, {}).get("mean") if totals else penalty.get(key),
                 "recorded_maps": totals.get(key, {}).get("count")}
                for key, label in (("death_count", "Deaths"), ("portal_spawned_count", "Portals placed"),
                                   ("cube_fizzled_count", "Cubes fizzled"))]
        result["penalty"] = [chart("Game event counts", rows, ["count"], chart_id="penalty_totals",
            kind="bar", ylabel="Mean per recorded map" if totals else "Count",
            note="Whole-run recorded events, including retries after death. Portal placements are action effort "
                 "and may be necessary for solving; they are not automatically mistakes. Missing counts are unknown.")]
        for field in ("portal_spawned", "cube_fizzled"):
            values = penalty.get("at_progress", {}).get(field, {})
            if values:
                points = [{"rank": int(rank), **value}
                          for rank, value in sorted(values.items(), key=lambda item: int(item[0]))]
                note = conditional_note.replace("Includes prior lives.", "Counts include prior lives.")
            else:
                points = sorted([{"rank": int(key.split("@p")[1]), "mean": value}
                                 for key, value in penalty.items() if key.startswith(field + "@p")],
                                key=lambda point: point["rank"])
                note = "Recorded whole-run count at first arrival to each milestone, including prior lives."
            if points:
                result["penalty"].append(chart(field.replace("_", " ").title() + " at milestone arrival",
                    points, ["mean"], chart_id="penalty_" + field, x="rank",
                    xlabel="Milestone rank (map-local)", ylabel="Recorded event count", step=False, note=note))
    return result


def run_behavior_charts(report: dict) -> dict[str, list[dict]]:
    """Share chart definitions between fresh runs and archived HTML refreshes."""
    families = ("information", "effort", "penalty", "memory")
    summary = {name: report.get(name, {}).get("metrics", {}) for name in families}
    summary["information"] = {**report.get("information", {}).get("metadata", {}), **summary["information"]}
    result = family_charts(summary)
    lives = report.get("effort", {}).get("series", {}).get("life_totals", [])
    if lives:
        for field, unit in (("path", "Source units"), ("view", "Degrees")):
            result.setdefault("effort", []).append(chart(
                field.title() + " per life", [{**row, "label": "Life " + str(row["life_id"])} for row in lives],
                [field], chart_id="effort_life_" + field, kind="bar", ylabel=unit, collapsed=True,
                note="Each bar is a separate life; missing sampling remains unknown."))
    return result
