"""Audit the entire planned cohort without silently dropping missing logs."""
from __future__ import annotations

import math
from collections.abc import Sequence

from pbench.eval.aggregates.budget import INFRASTRUCTURE_STATUSES
from pbench.eval.aggregates.progress import current_progress_at, valid_progress_runs
from pbench.eval.runlog import RunLog
from pbench.eval.types import RunEvaluation


def summarize_integrity(runs: Sequence[RunEvaluation], logs: Sequence[RunLog | None],
                        *, expected_map_runs: int | None = None) -> dict:
    if len(runs) != len(logs):
        raise ValueError("integrity requires one log slot per collected run")
    planned = len(runs) if expected_map_runs is None else expected_map_runs
    if type(planned) is not int or planned < len(runs):
        raise ValueError("planned map-runs must be an integer >= collected map-runs")
    present = [log for log in logs if log is not None]
    scored = valid_progress_runs(runs)
    mismatches = []
    untimed = unknown_ids = 0
    for run, _ in scored:
        progress = run.records["progress"]
        diagnostics = progress.get("diagnostics", {})
        untimed += diagnostics.get("untimed_progress_event_count", 0)
        unknown_ids += diagnostics.get("unknown_progress_id_count", 0)
        limit = run.records.get("run", {}).get("metadata", {}).get("time_limit_seconds")
        if type(limit) in (int, float) and limit > 0:
            endpoint = current_progress_at(progress.get("series", {}).get("time_curve", []), limit, "prefix")
            if not math.isclose(endpoint, progress["metrics"]["max_prefix"], abs_tol=1e-9):
                mismatches.append(run.run_id)
    missing_logs = len(runs) - len(present)
    missing_ends = sum(not log.run_end_present for log in present)
    infrastructure = sum(log.status in INFRASTRUCTURE_STATUSES for log in present)
    persistence = sum(bool(log.persistence_error) for log in present)
    invalid_records = sum(log.usage.invalid_record_count for log in present)
    return {"planned_map_runs": planned, "collected_map_runs": len(runs),
            "scored_map_runs": len(scored), "unique_maps": len({run.map_id for run in runs}),
            "missing_event_files": planned - len(runs), "excluded_unscorable_runs": len(runs) - len(scored),
            "missing_or_mismatched_run_logs": missing_logs,
            "missing_run_start_runs": sum(not log.run_start_present for log in present),
            "missing_run_end_runs": missing_ends,
            "missing_run_end_rate": missing_ends / len(present) if present else None,
            "infrastructure_error_runs": infrastructure, "persistence_error_runs": persistence,
            "invalid_log_records": invalid_records,
            "incomplete_model_traces": sum(not log.usage.trace_complete for log in present),
            "untimed_progress_event_count": untimed, "unknown_progress_id_count": unknown_ids,
            "curve_endpoint_mismatch_runs": mismatches,
            "complete": (bool(planned) and planned == len(runs) == len(scored) == len(present)
                         and not (missing_ends or infrastructure or persistence or invalid_records
                                  or untimed or unknown_ids or mismatches)
                         and all(log.run_start_present and log.usage.trace_complete for log in present))}
