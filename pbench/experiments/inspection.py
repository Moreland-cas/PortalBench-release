"""Operation-scoped inspection of batch artifacts; no persistent parse cache."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pbench.eval.evaluate_one import evaluate_context
from pbench.eval.runlog import RunLog, load_run_log
from pbench.eval.types import EvalContext
from pbench.eval.session_loader import build_eval_context_from_memory
from pbench.io import load_json as read_json

VALID_STOPS = {"completed", "time_limit", "model_call_limit", "decision_limit", "interaction_limit"}
ARTIFACT_NAMES = ("events.json", "decisions.jsonl", "manifest.json", "record.json",
                  "attempt.json")


@dataclass
class AttemptInspection:
    path: Path
    valid: bool = False
    reason: str = "missing_run"
    record: dict = field(default_factory=dict)
    manifest: dict = field(default_factory=dict)
    experiment: dict = field(default_factory=dict)
    invocation: dict = field(default_factory=dict)
    log: RunLog | None = None
    context: EvalContext | None = None


def inspect_attempt(attempt: Path, meta: dict, map_item: dict, *,
                    suite_dir: Path | None = None) -> AttemptInspection:
    """Validate complete logs and execution identities, without hash checks."""
    run = attempt.absolute()
    result = AttemptInspection(path=attempt)

    def reject(reason: str) -> AttemptInspection:
        result.reason = reason
        return result

    try:
        present = {name for name in ARTIFACT_NAMES if (run / name).is_file()}
        if (run / "record.json").is_file():
            result.record = read_json(run / "record.json")
        if "decisions.jsonl" not in present:
            return reject("missing_run")
        log = result.log = load_run_log(run)
        if not log or log.stop_reason not in VALID_STOPS:
            return reject((log.stop_reason if log else None) or "no_run_end")
        if log.persistence_error:
            return reject("persistence_error")
        if len(present) != len(ARTIFACT_NAMES):
            return reject("missing_artifacts")
        events = read_json(run / "events.json")
        provenance = result.manifest = read_json(run / "manifest.json")
        from pbench.experiments.storage import batch_revision
        record = result.record
        from pbench.experiments.storage import attempt_context
        from pbench.experiments.run_config import config_from_settings
        attempt, actual_meta, invocation, directory = attempt_context(run / "attempt.json", records_dir=suite_dir)
        actual, _ = batch_revision(actual_meta, attempt["invocation_id"])
        result.experiment = actual
        result.invocation = invocation
        if provenance.get("schema_version") != 5:
            return reject("manifest_format_mismatch")
        if any(provenance.get(key) != attempt[key] for key in
               ("batch_id", "invocation_id")):
            return reject("invocation_identity_mismatch")
        if attempt["map"] != map_item["map"]:
            return reject("map_mismatch")
        invocation_path = directory / "invocations" / f"{invocation['id']}.json"
        expected = config_from_settings(actual, runtime_config=invocation_path,
            map_yaml=directory / attempt["map_path"], output_dir=run, run_id=attempt["run_id"])
        run_id = record.get("run_id")
        if (not isinstance(run_id, str) or not run_id or not log.run_identity_complete or
                any(value != run_id for value in (log.run_id, provenance.get("run_id"),
                                                  events.get("run", {}).get("run_id"),
                                                  expected.run.run_id))):
            return reject("run_identity_mismatch")
        if not log or not log.run_start_present or not log.run_end_present or not log.usage.trace_complete:
            return reject("incomplete_trace")
        # Keep JSON parsing above: a truncated events file must not qualify.
        if not events:
            return reject("empty_events")
        result.context = build_eval_context_from_memory(
            session_payload=events, session_path=run / "events.json")
        evaluated = evaluate_context(result.context, session_path=run / "events.json", metrics=("progress",))
        progress = evaluated.records["progress"]
        if (evaluated.map_id != log.map_id or
                (map_item.get("map_id") is not None and evaluated.map_id != map_item["map_id"]) or
                progress.get("metrics", {}).get("max_prefix") is None or
                (progress.get("metadata", {}).get("total") or 0) <= 0):
            return reject("invalid_score_or_map_identity")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return reject(f"invalid_artifacts: {exc}")
    result.valid = True
    result.reason = log.stop_reason
    return result
