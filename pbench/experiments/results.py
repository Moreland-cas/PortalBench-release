"""Selected batch attempts and complete offline evaluation."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from pbench.experiments.registry import RESULTS_NAME, read_meta
from pbench.io import atomic_write_json

def iter_run_records(run_dir: str | Path, *, record_type: str | None = None) -> Iterator[dict]:
    """Yield parsed decisions.jsonl records, skipping torn/unparseable lines."""
    log = Path(run_dir) / "decisions.jsonl"
    if not log.is_file():
        return
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if record_type is None or record.get("type") == record_type:
            yield record


def read_last_run_end(run_dir: str | Path) -> dict[str, Any]:
    """The last ``run_end`` record of a run, or ``{}`` when absent."""
    end: dict[str, Any] = {}
    for record in iter_run_records(run_dir, record_type="run_end"):
        end = record
    return end


def selected_run_dirs(suite_dir: Path) -> list[Path]:
    """First valid attempt per frozen map, in the planned map order."""
    from pbench.experiments.batch import scan_batch

    meta = read_meta(suite_dir)
    if meta is None:
        raise ValueError(f"no batch record at {suite_dir}")
    state = scan_batch(suite_dir, meta)
    return _selected_run_dirs(suite_dir, meta, state)


def _selected_run_dirs(suite_dir: Path, meta: dict, state: dict) -> list[Path]:
    """Resolve one already-validated cohort without rescanning attempts."""
    if not state["complete"]:
        raise ValueError(f"batch incomplete: {state['counts']}; resume before merging results")
    return [(suite_dir / state["selection"][item["map"]]["run_dir"]).resolve()
            for item in meta["maps"]]


def _flatten_run(run: dict[str, Any], log: Any, *, provenance: dict | None = None) -> dict[str, Any]:
    from pbench.eval.aggregates.budget import run_budget

    if log is not None and log.map_id is not None and log.map_id != run.get("map_id"):
        log = None
    records = run.get("records", {})
    task = records.get("task", {}).get("metrics", {})
    progress = records.get("progress", {}).get("metrics", {})
    progress_meta = records.get("progress", {}).get("metadata", {})
    information = records.get("information", {}).get("metrics", {})
    information_meta = records.get("information", {}).get("metadata", {})
    usage = log.usage if log else None
    if provenance is None and log:
        path = Path(log.run_dir) / "manifest.json"
        if path.is_file():
            provenance = json.loads(path.read_text(encoding="utf-8"))
    return {
        "run_id": log.run_id if log else None,
        "map": run.get("map_id"),
        "map_spec_source": records.get("run", {}).get("metadata", {}).get("map_spec_source"),
        "provenance": provenance or {},
        "status": (log.status if log else None),
        "completed": bool(task.get("success")),
        "progress_semantics": progress_meta.get("semantics"),
        "progress_max": progress.get("max_normalized"),
        "progress_prefix": progress.get("max_prefix"),
        "progress_total": progress_meta.get("total"),
        "progress_curve": records.get("progress", {}).get("series", {}).get("time_curve", []),
        "progress_call_curve": records.get("progress", {}).get("series", {}).get("call_curve", []),
        "unattributed_progress_event_count": records.get("progress", {}).get("diagnostics", {}).get("unattributed_progress_event_count", 0),
        "untimed_progress_event_count": records.get("progress", {}).get("diagnostics", {}).get("untimed_progress_event_count", 0),
        "unknown_progress_id_count": records.get("progress", {}).get("diagnostics", {}).get("unknown_progress_id_count", 0),
        "progress_raw": f"{progress.get('max_prefix')}/{progress_meta.get('total')}",
        "seen_count": information.get("seen_count"),
        "trigger_count": information.get("trigger_count"),
        "key_entity_seen_rate": information.get("key_entity_seen_rate"),
        "key_entity_seen_count": information.get("key_entity_seen_count"),
        "key_entity_total": information_meta.get("key_entity_total"),
        "key_entity_trigger_rate": information.get("key_entity_trigger_rate"),
        "key_entity_trigger_count": information.get("key_entity_trigger_count"),
        "key_trigger_total": information_meta.get("key_trigger_total"),
        "decisions": log.decisions if log else None,
        "model_calls": usage.calls if usage else None,
        "max_model_calls": log.max_model_calls if log else None,
        "max_interactions": log.max_interactions if log else None,
        "interactions": log.interaction_count if log else None,
        "time_limit_seconds": log.time_limit_seconds if log else None,
        "wall_s": log.wall_elapsed_seconds if log else None,
        "api_s": log.model_api_seconds if log else None,
        "game_time_seconds": log.game_time_seconds if log else None,
        "model_response_seconds": log.model_response_seconds if log else None,
        "model_request_recovery_seconds": log.model_request_recovery_seconds if log else None,
        "prompt_tokens": usage.prompt_tokens if usage else None,
        "completion_tokens": usage.completion_tokens if usage else None,
        "reasoning_tokens": usage.reasoning_tokens if usage else None,
        "cache_write_tokens": usage.cache_write_tokens if usage else None,
        "reported_cache_write_tokens": usage.reported_cache_write_tokens if usage else None,
        "cost_usd": usage.cost_usd if usage else None,
        "reported_cost_usd": usage.reported_cost_usd if usage else None,
        "cost_details": dict(usage.cost_details) if usage else {},
        "cost_reported_calls": usage.cost_reported_calls if usage else None,
        "missing_input_usage_calls": usage.missing_prompt_usage_calls if usage else None,
        "missing_output_usage_calls": usage.missing_completion_usage_calls if usage else None,
        "failed_model_attempts": usage.failed_attempts if usage else None,
        "run_end_present": log.run_end_present if log else False,
        "persistence_error": log.persistence_error if log else None,
        "model_trace_complete": usage.trace_complete if usage else False,
        "budget": run_budget(log) if log else None,
        "effort": records.get("effort", {}),
    }


def evaluate_batch(
    suite_dir: str | Path,
    *,
    progress_budgets: tuple[float, ...] | None = None,
    allow_partial: bool = False,
) -> dict[str, Any]:
    """Evaluate a batch, or an explicit valid subset, and persist JSON/HTML.

    The full summary aggregates plus one flat row per run land in the
    experiment's records; anything finer is recomputable offline from
    events.json + decisions.jsonl under run_data.
    """
    import dataclasses

    from pbench.eval.evaluate_multiple import evaluate_multiple_runs
    from pbench.eval.report import write_suite_reports

    suite_dir = Path(suite_dir)
    from pbench.experiments.batch import inspect_batch
    from pbench.experiments.provenance import source_identity
    meta = read_meta(suite_dir)
    if meta is None:
        raise ValueError(f"no batch record at {suite_dir}")
    inspection = inspect_batch(suite_dir, meta)
    state = inspection.status
    if allow_partial:
        run_dirs = [attempt.path.resolve() for attempt in inspection.selected.values()]
    else:
        run_dirs = _selected_run_dirs(suite_dir, meta, state)
    expected = len(meta["maps"])
    selected = list(inspection.selected.values())
    contexts = {attempt.path.resolve(): attempt.context for attempt in selected}
    run_logs = {attempt.path.resolve(): attempt.log for attempt in selected}
    result = evaluate_multiple_runs(run_dirs, progress_budgets=progress_budgets,
                                    expected_map_runs=len(selected) if allow_partial else expected,
                                    contexts=contexts, run_logs=run_logs)
    result['summary']['costs'] = state['cost_breakdown']
    if allow_partial:
        result['summary']['integrity']['scope'] = 'selected_valid_maps_only; see coverage for full batch'
    rows = []
    invocations = {}
    for run, attempt in zip(result["runs"], selected, strict=True):
        rows.append(_flatten_run(dataclasses.asdict(run), attempt.log, provenance=attempt.manifest))
        invocations[attempt.invocation["id"]] = attempt.invocation
    payload = {
        "schema_version": 3,
        "id": suite_dir.name,
        "experiment": meta["config"],
        "invocations": invocations,
        "n_runs": len(run_dirs),
        "runs": rows,
        "summary": result["summary"],
    }
    if meta.get("execution_revisions"):
        payload["execution_revisions"] = meta["execution_revisions"]
    timing_path = suite_dir / "timing.json"
    if timing_path.is_file():
        from pbench.eval.report_schema import read_timing_snapshot
        payload["timing"] = read_timing_snapshot(timing_path, payload["id"])
    if (not allow_partial and len(rows) != len(meta["maps"])) or any(row.get("progress_prefix") is None or
            row.get("progress_total") is None for row in rows):
        raise ValueError("batch evaluation did not produce a score for every planned map")
    current_meta = read_meta(suite_dir)
    if any(current_meta.get(key) != meta.get(key) for key in
           ("config", "maps", "source", "benchmark_profile",
            "output_limit_compatibility")):
        raise ValueError("frozen batch conditions changed during evaluation; evaluate again")
    payload.update(complete=state["complete"], partial=allow_partial,
                   snapshot_at=datetime.now(timezone.utc).isoformat(),
                   coverage={"planned": expected, "valid": len(rows), "counts": state["counts"],
                             "lifecycle": state.get("lifecycle"),
                             "missing": [row for row in state["maps"] if row["state"] != "valid"]},
                   attempt_usage=state.get("attempt_usage", {}),
                   selection={name: state["selection"][name] for name in inspection.selected},
                   evaluator_source=source_identity())
    atomic_write_json(suite_dir / ("partial-results.json" if allow_partial else RESULTS_NAME), payload)
    report_path = write_suite_reports(suite_dir, result["runs"], payload, run_logs=run_logs)
    task_summary = payload["summary"].get("task", {})
    progress_summary = payload["summary"].get("progress", {})
    print(
        f"{suite_dir.name}: {len(rows)} runs evaluated; "
        f"milestone_progress={progress_summary.get('final_progress')}; "
        f"success_rate={task_summary.get('success_rate')}; report={report_path}"
    )
    return payload
