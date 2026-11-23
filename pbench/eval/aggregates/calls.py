"""Milestone-weighted progress on the completed-model-return clock."""
from __future__ import annotations

from collections.abc import Sequence

from pbench.eval.aggregates.budget import INFRASTRUCTURE_STATUSES
from pbench.eval.aggregates.progress import current_progress_at, valid_progress_runs
from pbench.eval.runlog import RunLog
from pbench.eval.types import RunEvaluation


def summarize_call_progress(runs: Sequence[RunEvaluation], logs: Sequence[RunLog | None]) -> dict:
    if len(runs) != len(logs):
        raise ValueError("call progress requires one log slot per run")
    by_run = {id(run): log for run, log in zip(runs, logs)}
    valid = valid_progress_runs(runs)
    limits = [by_run[id(run)].max_model_calls if by_run[id(run)] is not None else None
              for run, _ in valid]
    budget = min(limits) if limits and all(type(c) is int and c > 0 for c in limits) else None
    missing = 0
    for run, _ in valid:
        log = by_run[id(run)]
        progress = run.records["progress"]
        series = progress.get("series", {}).get("call_curve")
        attributed = (series is not None
                      and not progress.get("diagnostics", {}).get("unattributed_progress_event_count", 0)
                      and not progress.get("diagnostics", {}).get("unknown_progress_id_count", 0))
        endpoint = (current_progress_at(series, log.usage.calls, "prefix")
                    if log is not None and attributed else None)
        if (log is None or not log.usage.trace_complete or log.persistence_error
                or log.status in INFRASTRUCTURE_STATUSES
                or not attributed or endpoint != progress["metrics"]["max_prefix"]):
            missing += 1
    complete = bool(valid) and budget is not None and missing == 0
    checkpoints = sorted({*(c for c in (50, 100, 200, 300) if budget is not None and c <= budget),
                          *([budget] if budget is not None else [])})
    times = sorted({*range(0, budget + 1, 10), *checkpoints,
                    *(p["t"] for run, _ in valid
                      for p in run.records["progress"].get("series", {}).get("call_curve", [])
                      if 0 <= p["t"] <= budget)}) if budget is not None else []
    total = sum(k for _, k in valid)
    def score(c):
        if not complete:
            return None
        return sum(current_progress_at(run.records["progress"]["series"]["call_curve"], c, "prefix")
                   for run, _ in valid) / total
    return {"aggregation": "milestone_weighted_v1", "clock": "completed_model_returns",
            "n": len(valid), "total_milestones": total, "budget_calls": budget,
            "complete": complete, "incomplete_runs": missing,
            **{f"progress@{c}calls": score(c) for c in checkpoints},
            "curve": {"calls": times, "mean": [score(c) for c in times]}}
