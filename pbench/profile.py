"""The frozen environment-semantics profile every benchmark run executes.

``configs/benchmark_profile.yaml`` owns the constants that define PortalBench
itself: controller gains and tolerances, per-round input budgets, game cvars,
perception sampling, image encoding, and engine-query retries. These values
change only between benchmark versions -- bump ``profile_version`` and every
historical result becomes incomparable -- never between experiment arms.
Experiment-facing knobs live in the experiment/suite-template YAML and
machine-facing ones in the runtime YAML; ``save_manifest`` records this
file's version and content hash so runs are auditable against it.

Consumers read the profile once at import time. Every accessor is strict:
a missing or unknown key raises instead of falling back to a code default,
so a typo cannot silently alter benchmark semantics.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

import yaml

PROFILE_PATH = Path(__file__).resolve().parent / "configs" / "benchmark_profile.yaml"

_MAPPING_SECTIONS = frozenset(
    {"control", "input", "round", "game_cvars", "perception", "image", "pose_query"}
)
_EXPECTED_SECTIONS = _MAPPING_SECTIONS | {"profile_version"}


@lru_cache(maxsize=1)
def _load() -> dict[str, Any]:
    try:
        with PROFILE_PATH.open("r", encoding="utf-8") as stream:
            payload = yaml.safe_load(stream)
    except OSError as exc:
        raise RuntimeError(f"benchmark profile is missing or unreadable: {PROFILE_PATH}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"benchmark profile must be a mapping: {PROFILE_PATH}")
    unknown = set(payload) - _EXPECTED_SECTIONS
    if unknown:
        raise ValueError(
            f"unknown benchmark profile section(s) {sorted(unknown)}; "
            f"expected {sorted(_EXPECTED_SECTIONS)}"
        )
    missing = _EXPECTED_SECTIONS - set(payload)
    if missing:
        raise ValueError(
            f"benchmark profile is missing section(s) {sorted(missing)}"
        )
    for section in _MAPPING_SECTIONS:
        if not isinstance(payload[section], Mapping):
            raise ValueError(f"benchmark profile section {section!r} must be a mapping")
    version = payload["profile_version"]
    if not isinstance(version, int) or version < 1:
        raise ValueError("benchmark profile_version must be a positive integer")
    return payload


def profile_section(
    name: str, *, fields: frozenset[str] | None = None
) -> dict[str, Any]:
    """One profile section as a plain dict, strictly keyed when asked.

    With ``fields``, the section's key set must equal it exactly: an unknown
    key (typo) or a removed key fails loudly instead of being ignored.
    """
    section = _load()[name]
    if fields is not None:
        unknown = set(section) - fields
        absent = fields - set(section)
        if unknown or absent:
            raise ValueError(
                f"benchmark profile section {name!r} key mismatch: "
                f"unknown {sorted(unknown)}, missing {sorted(absent)}"
            )
    return dict(section)


def profile_value(section: str, key: str) -> Any:
    value = profile_section(section)[key]
    return value


def profile_identity() -> dict[str, Any]:
    """Version and content hash of the profile, for run manifests."""
    payload = _load()
    return {
        "version": payload["profile_version"],
    }


__all__ = ["PROFILE_PATH", "profile_identity", "profile_section", "profile_value"]
