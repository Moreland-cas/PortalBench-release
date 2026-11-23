"""Portable experiment settings and source identity, without credentials."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from pathlib import Path
import subprocess
import uuid
from typing import Any, Mapping

import yaml

from pbench.paths import source_checkout
from pbench.env.benchmark.task import ENV_PROTOCOL_VERSION as AGENT_PROTOCOL_VERSION
from pbench.io import atomic_write_json
from pbench.profile import profile_identity


def public_settings(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    if isinstance(value, Mapping):
        return {
            str(key): (
                "<redacted>" if any(word in str(key).lower() for word in
                                     ("api_key", "apikey", "password", "secret", "access_token", "authorization"))
                else public_settings(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [public_settings(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def source_identity() -> dict[str, Any]:
    result: dict[str, Any] = {"dirty": None}
    checkout = source_checkout()
    try:
        if checkout is None:
            raise OSError("installed package has no source checkout")
        result["dirty"] = bool(subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=checkout, text=True,
            stderr=subprocess.DEVNULL, timeout=5,
        ).strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def resolved_experiment_settings(config) -> dict:
    from pbench.harnesses.common.model_settings import resolve_model_settings
    value = public_settings(config)
    if not isinstance(value, dict) or any(not isinstance(value.get(key), dict)
                                          for key in ("agent", "environment", "run")):
        raise ValueError("resolved experiment requires agent, environment and run objects")
    settings = value.setdefault("agent", {}).setdefault("settings", {})
    settings["model"] = resolve_model_settings(settings.get("model") or {})
    return value


def scientific_settings(config) -> dict:
    """Shared conditions, without machine paths, credentials or execution identity."""
    value = resolved_experiment_settings(config)
    value.pop("runtime_config", None)
    for key in ("output_dir", "output_layout", "run_id"):
        value.get("run", {}).pop(key, None)
    value.get("environment", {}).pop("map_yaml", None)
    value.get("agent", {}).get("settings", {}).get("model", {}).pop("api_key", None)
    return value


def manifest_experiment(manifest: dict, base: Path, *, records_dir: Path | None = None) -> dict:
    """Batch runs reference one frozen config; standalone runs embed it once."""
    if manifest.get("schema_version") != 5:
        raise ValueError("only manifest schema_version=5 is supported; create a new run")
    if "batch_id" in manifest:
        from pbench.experiments.storage import attempt_context, batch_revision
        _, meta, _, _ = attempt_context(base / "attempt.json", records_dir=records_dir)
        value, _ = batch_revision(meta, manifest.get("invocation_id"))
    else:
        value = manifest["experiment"]
    return value


def save_manifest(path: Path, config, *, supervised: bool, run_id: str | None = None) -> None:
    manifest = {
        "schema_version": 5,
        "run_id": run_id or config.run.run_id or uuid.uuid4().hex,
        "agent_protocol_version": AGENT_PROTOCOL_VERSION,
        "annotation_source": "engine_object_boxes",
        "high_level_target_search": "engine_geometry_not_visibility_limited",
        "benchmark_profile": profile_identity(),
        "source": source_identity(),
        "supervised": supervised,
    }
    input_path = path.parent / "attempt.json"
    if input_path.is_file():
        from pbench.experiments.storage import attempt_context
        attempt, _, _, _ = attempt_context(input_path)
        manifest.update({key: attempt[key] for key in ("batch_id", "invocation_id")})
    else:
        runtime = None
        if Path(config.runtime_config).is_file():
            runtime = yaml.safe_load(Path(config.runtime_config).read_text(encoding="utf-8"))
        from pbench.paths import metadata_without_absolute_paths
        manifest.update(experiment=scientific_settings(config),
                        runtime=metadata_without_absolute_paths(public_settings(runtime)))
    atomic_write_json(path, manifest)
