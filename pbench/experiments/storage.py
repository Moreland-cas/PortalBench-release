"""Batch conditions, invocation runtime, and small attempt execution inputs."""
from __future__ import annotations

from pathlib import Path
from copy import deepcopy

from pbench.io import load_json, atomic_write_json
from pbench.experiments.supervision import RunIntegrityError


def locate_batch(attempt_file: Path) -> Path:
    """One locator per data batch bridges custom record roots and SSD links."""
    root = attempt_file.absolute().parents[3]
    locator = load_json(root / "batch.json")
    if locator["batch_id"] != root.name:
        raise RunIntegrityError("data batch locator identity mismatch")
    from pbench.paths import resolve_reference
    return resolve_reference(locator["records_dir"], root)


def write_locator(data_dir: Path, records_dir: Path, batch_id: str) -> None:
    from pbench.paths import relative_reference
    reference = relative_reference(records_dir, data_dir)
    atomic_write_json(data_dir.absolute() / "batch.json",
                      {"batch_id": batch_id, "records_dir": reference})


def batch_conditions(meta: dict) -> dict:
    """Read batch settings and validate explicit budgets."""
    value = meta["config"]
    for key in ("time_limit_seconds", "max_interactions", "max_model_calls"):
        if key in meta and meta[key] != value["run"].get(key):
            raise RunIntegrityError("frozen batch conditions or budgets changed")
    if "output_limit_compatibility" in meta:
        _previous_output_limit_conditions(meta)
    return value


def _previous_output_limit_conditions(meta: dict) -> dict:
    """Reconstruct the settings before the output limit was added."""
    revision = meta["output_limit_compatibility"]
    if (revision.get("version") != 1 or revision.get("previous_max_tokens") is not None
            or not isinstance(revision.get("previous_invocation_ids"), list)):
        raise RunIntegrityError("invalid output limit compatibility metadata")
    current = meta["config"]["agent"]["settings"]["model"].get("max_tokens")
    if type(current) is not int or current <= 0:
        raise RunIntegrityError("output limit compatibility requires a positive max_tokens")
    previous = deepcopy(meta["config"])
    previous["agent"]["settings"]["model"]["max_tokens"] = None
    return previous


def batch_revision(meta: dict, invocation_id: str | None) -> tuple[dict, dict]:
    """Resolve a historical output limit by its original invocation ID."""
    current = batch_conditions(meta)
    revision = meta.get("output_limit_compatibility", {})
    if revision and invocation_id in revision["previous_invocation_ids"]:
        return _previous_output_limit_conditions(meta), revision["previous_source"]
    return current, meta["source"]


def invocation_conditions(meta: dict, invocation_id: str) -> dict:
    """Resolve an imported invocation's original settings and source identity."""
    snapshot = meta.get("execution_revisions", {}).get(invocation_id)
    if snapshot is None:
        return meta
    batch_conditions(snapshot)
    return snapshot


def attempt_context(path: Path, *, records_dir: Path | None = None) -> tuple[dict, dict, dict, Path]:
    attempt = load_json(path)
    required = {"batch_id", "invocation_id", "map", "map_path", "run_id"}
    if set(attempt) - {"invocation_sha256"} != required:
        raise RunIntegrityError("attempt input permits only identity, invocation and map fields")
    for key in ("batch_id", "invocation_id"):
        value = attempt[key]
        if not isinstance(value, str) or not value or Path(value).name != value or value in {".", ".."}:
            raise RunIntegrityError(f"invalid {key}")
    directory = records_dir or locate_batch(path)
    meta = load_json(directory / "experiment.json")
    if meta["id"] != attempt["batch_id"]:
        raise RunIntegrityError("attempt batch identity mismatch")
    batch_conditions(meta)
    invocation_path = directory / "invocations" / f"{attempt['invocation_id']}.json"
    invocation = load_json(invocation_path)
    if (invocation["id"] != attempt["invocation_id"] or invocation["batch_id"] != meta["id"]
            or attempt["map"] not in invocation["maps"]
            or attempt["map"] not in {item["map"] for item in meta["maps"]}):
        raise RunIntegrityError("attempt invocation or map identity mismatch")
    return attempt, invocation_conditions(meta, invocation["id"]), invocation, directory
