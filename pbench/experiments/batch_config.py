"""Frozen batch configuration, resource defaults, and GPU selections."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
import yaml

from pbench.paths import package_root

PACKAGE_ROOT = package_root()
SPECS_DIR = PACKAGE_ROOT / "maps" / "specs"
CONFIGS_DIR = PACKAGE_ROOT / "configs"
DEFAULT_RUNTIME_CONFIG = CONFIGS_DIR / "runtime" / "portal.yaml"
DEFAULT_PER_RUN_TIMEOUT_S = 8 * 60 * 60


def parse_gpu_spec(spec: str) -> list[int]:
    """Parse a ``--gpus`` spec into an ordered list of GPU indices.

    Supported forms: comma-separated indices and inclusive ranges, freely
    mixed (``"0,1,2,3"``, ``"4-7"``, ``"0-3,7"``). Order is preserved;
    duplicates are dropped (first occurrence wins) because the value is only
    consumed modulo its length by the lane allocator.
    """
    ids: list[int] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            lo, _, hi = token.partition("-")
            if not (lo.strip().isdigit() and hi.strip().isdigit()):
                raise ValueError(f"invalid GPU range {token!r} in --gpus {spec!r}")
            start, end = int(lo), int(hi)
            if start > end:
                raise ValueError(f"inverted GPU range {token!r} in --gpus {spec!r}")
            ids.extend(range(start, end + 1))
        elif token.isdigit():
            ids.append(int(token))
        else:
            raise ValueError(f"invalid GPU id {token!r} in --gpus {spec!r}")
    if not ids:
        raise ValueError(f"--gpus {spec!r} selects no GPUs")
    seen: set[int] = set()
    return [i for i in ids if not (i in seen or seen.add(i))]


DRIVER_OWNED_KEYS = frozenset(
    {
        "runtime_config",
        "environment.map_yaml",
        "run.time_limit_seconds",
        "run.max_model_calls",
        "run.max_interactions",
        "run.output_dir",
        "run.run_id",
        "agent_model.api_key",
    }
)


def _set_path(mapping: dict[str, Any], dotted: str, value: Any) -> None:
    """Set one leaf at a dotted path, creating missing mapping levels.

    Only used on already-parsed experiment-config dicts; unknown keys it
    creates are rejected downstream by load_experiment_config's strict
    whitelists, which run on the first rendered config before any launch.
    """
    parts = dotted.split(".")
    node: dict[str, Any] = mapping
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _has_path(mapping: dict[str, Any], dotted: str) -> bool:
    node: Any = mapping
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def load_batch_snapshot(template_text: str) -> dict[str, Any]:
    """Parse a frozen batch snapshot: a valid experiment YAML minus driver-owned keys.

    Valid-YAML templates (no ``{placeholder}`` dialect) can be linted and
    schema-checked as-is; the driver-owned keys are injected programmatically
    per map, and a template that tries to set one fails loudly instead of
    being silently overwritten.
    """
    try:
        data = yaml.safe_load(template_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"template is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("batch snapshot must be a YAML mapping")
    present = sorted(path for path in DRIVER_OWNED_KEYS if _has_path(data, path))
    if present:
        raise ValueError(
            f"template sets driver-owned key(s) {present}; the batch driver injects "
            "these per map (map, budgets, output_dir, api_key, runtime_config) "
            "— remove them from the template"
        )
    return data


def render_batch_config(
    template: dict[str, Any],
    *,
    runtime_config: Path,
    map_yaml: Path,
    time_limit: float,
    max_model_calls: int | None = None,
    max_interactions: int | None = None,
    output_dir: Path,
) -> dict[str, Any]:
    """One per-map experiment config: template copy + driver-owned injection."""
    config = copy.deepcopy(template)
    _set_path(config, "runtime_config", str(runtime_config))
    _set_path(config, "environment.map_yaml", str(map_yaml))
    _set_path(config, "run.time_limit_seconds", float(time_limit))
    if max_interactions is not None:
        _set_path(config, "run.max_interactions", int(max_interactions))
    if max_model_calls is not None:
        _set_path(config, "run.max_model_calls", int(max_model_calls))
    _set_path(config, "run.output_dir", str(output_dir))
    # Key-free by design: workers read OPENAI_API_KEY from the inherited
    # environment (set by the batch driver), so no generated config or
    # record ever contains the key.
    _set_path(config, "agent_model.api_key", None)
    return config


def dump_config(config: dict[str, Any]) -> str:
    """Serialize a composed authoring input without comments."""
    return yaml.safe_dump(config, sort_keys=False, allow_unicode=True)


def budget_kwargs(metadata: dict) -> dict:
    """Preserve budget semantics when reading new or historical snapshots."""
    return {key: metadata[key] for key in ("max_interactions", "max_model_calls")
            if metadata.get(key) is not None}
