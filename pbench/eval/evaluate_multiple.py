from __future__ import annotations

"""Multi-run evaluation entrypoints."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pbench.eval.aggregates import (
    summarize_effort,
    summarize_friction,
    summarize_information,
    summarize_memory,
    summarize_outcome,
    summarize_penalty,
    summarize_progress,
    summarize_task,
    summarize_usage,
)
from pbench.eval.evaluate_one import evaluate_context, evaluate_run
from pbench.eval.aggregates.progress import valid_progress_runs, plot_progress_curve
from pbench.eval.aggregates.tokens import summarize_token_timeline
from pbench.eval.aggregates.budget import summarize_budget
from pbench.eval.aggregates.integrity import summarize_integrity
from pbench.eval.aggregates.calls import summarize_call_progress
from pbench.eval.runlog import RunLog, load_run_log
from pbench.eval.types import EvalContext, RunEvaluation


def evaluate_multiple_runs(
    run_dirs: Sequence[str | Path],
    *,
    metrics: Sequence[str] | None = None,
    progress_budgets: Sequence[float] | None = None,
    expected_map_runs: int | None = None,
    progress_curve_step_seconds: float = 10.0,
    plot_progress: bool = False,
    progress_plot_path: str | Path | None = None,
    contexts: Mapping[Path, EvalContext] | None = None,
    run_logs: Mapping[Path, RunLog | None] | None = None,
) -> dict[str, Any]:
    """Evaluate run directories and return per-run results plus summaries.

    Optional preloaded inputs belong to one operation and are keyed by resolved
    run directories. A supplied mapping must cover the cohort; missing entries
    raise instead of silently reading a different version from disk.
    """

    runs = []
    for run_dir in run_dirs:
        run_dir = Path(run_dir)
        session_path = run_dir / "events.json"
        runs.append(evaluate_run(session_path, metrics=metrics) if contexts is None else
                    evaluate_context(contexts[run_dir.resolve()], session_path=session_path, metrics=metrics))
    return {
        "runs": runs,
        "summary": summarize_evaluations(
            runs,
            progress_budgets=progress_budgets,
            progress_curve_step_seconds=progress_curve_step_seconds,
            plot_progress=plot_progress,
            progress_plot_path=progress_plot_path,
            expected_map_runs=expected_map_runs,
            run_logs=run_logs,
        ),
    }


def summarize_evaluations(
    runs: Sequence[RunEvaluation],
    *,
    progress_budgets: Sequence[float] | None = None,
    expected_map_runs: int | None = None,
    progress_curve_step_seconds: float = 10.0,
    plot_progress: bool = False,
    progress_plot_path: str | Path | None = None,
    run_logs: Mapping[Path, RunLog | None] | None = None,
) -> dict[str, Any]:
    """Aggregate already evaluated runs.

    Besides the session-based metric families, the runlog families
    (outcome / usage / friction / memory) are merged in whenever each
    run directory also carries a ``decisions.jsonl`` audit trail; suites
    without it keep the historical summary shape.
    """

    summary: dict[str, Any] = {
        "task": summarize_task(runs),
        "information": summarize_information(runs),
        "effort": summarize_effort(runs),
        "penalty": summarize_penalty(runs),
        "progress": summarize_progress(
            runs,
            budgets=progress_budgets,
            curve_step_seconds=progress_curve_step_seconds,
        ),
    }
    pairs = _run_log_pairs(runs, run_logs=run_logs)
    by_run = {id(run): log for run, log in pairs}
    aligned_logs = [by_run.get(id(run)) for run in runs]
    summary["integrity"] = summarize_integrity(runs, aligned_logs, expected_map_runs=expected_map_runs)
    summary["call_progress"] = summarize_call_progress(runs, aligned_logs)
    if pairs:
        logs = [log for _, log in pairs]
        summary["outcome"] = summarize_outcome(logs)
        summary["usage"] = summarize_usage(logs)
        summary["friction"] = summarize_friction(logs)
        summary["memory"] = summarize_memory(logs)
        summary["budget"] = summarize_budget(logs)
    scored = [run for run, _ in valid_progress_runs(runs)]
    if scored:
        limits = [run.records.get("run", {}).get("metadata", {}).get("time_limit_seconds")
                  for run in scored]
        budget = (min(float(limit) for limit in limits)
                  if all(isinstance(limit, (int, float)) and limit > 0 for limit in limits)
                  else None)
        if "usage" not in summary:
            summary["usage"] = summarize_usage([])
        summary["usage"]["token_timeline"] = summarize_token_timeline(
            [by_run.get(id(run)) for run in scored], budget_seconds=budget)
    integrity = summary["integrity"]
    curve_incomplete = (integrity["missing_event_files"]
                        or integrity["excluded_unscorable_runs"]
                        or integrity["untimed_progress_event_count"]
                        or integrity["unknown_progress_id_count"]
                        or integrity["curve_endpoint_mismatch_runs"]
                        or integrity["infrastructure_error_runs"]
                        or integrity["persistence_error_runs"]
                        or integrity["missing_run_end_runs"]
                        or (pairs and integrity["missing_or_mismatched_run_logs"]))
    summary["progress"]["curve"]["complete"] = not bool(curve_incomplete)
    if curve_incomplete:
        summary["progress"]["curve"]["mean"] = [None] * len(summary["progress"]["curve"]["times"])
        for key in summary["progress"]:
            if key.startswith("progress@"):
                summary["progress"][key] = None
    if plot_progress:
        summary["progress"]["curve_plot"] = plot_progress_curve(
            summary["progress"]["curve"], output_path=progress_plot_path)
    if integrity["missing_event_files"]:
        summary["call_progress"]["complete"] = False
        summary["call_progress"]["missing_planned_runs"] = integrity["missing_event_files"]
        summary["call_progress"]["curve"]["mean"] = [None] * len(summary["call_progress"]["curve"]["calls"])
        for key in summary["call_progress"]:
            if key.startswith("progress@"):
                summary["call_progress"][key] = None
    if "usage" in summary:
        cohort_complete = len(pairs) == len(runs) == integrity["planned_map_runs"]
        summary["usage"]["cohort_complete"] = cohort_complete
        if not cohort_complete:
            for key in ("cost_usd_total", "input_tokens_total", "output_tokens_total", "cache_write_tokens_total",
                        "model_response_seconds_total", "model_request_recovery_seconds_total",
                        "cached_fraction", "reasoning_fraction"):
                summary["usage"][key] = None
    return summary


def _run_log_pairs(
    runs: Sequence[RunEvaluation],
    *,
    run_logs: Mapping[Path, RunLog | None] | None = None,
) -> list[tuple[RunEvaluation, RunLog]]:
    """Load ``decisions.jsonl`` next to each session, keyed by map identity.

    Logs whose ``run_start.map_id`` disagrees with the session's
    ``map_id`` (a corrupted pairing) are dropped; each runlog block
    reports its own ``n`` so the gap stays visible.
    """

    pairs = []
    for run in runs:
        if run.session_path is None:
            continue
        directory = run.session_path.parent
        log = load_run_log(directory) if run_logs is None else run_logs[directory.resolve()]
        if log is None:
            continue
        if log.map_id is not None and log.map_id != run.map_id:
            continue
        pairs.append((run, log))
    return pairs
