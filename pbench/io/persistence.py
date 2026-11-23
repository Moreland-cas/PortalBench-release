"""Durable atomic JSON replacement shared by sessions and batch management."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any


def _json_default(value: Any) -> str:
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def atomic_write_json(path: str | Path, payload: Any) -> None:
    """Replace after serialization, flush and fsync; preserve old data on failure.

    Unique same-directory temporary files avoid writer name collisions. Callers
    remain responsible for ownership when several writers update shared state.
    Only paths receive implicit conversion; unsupported values fail explicitly.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Use the physical parent for temporary-file IO through Windows junctions.
    # File references in the payload are computed by callers and stay relative;
    # keep the final filename unresolved so replacing a file symlink is unchanged.
    path = path.parent.resolve() / path.name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as file:
            temporary = Path(file.name)
            json.dump(payload, file, ensure_ascii=False, indent=2, default=_json_default)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_json(path: str | Path) -> dict[str, Any]:
    """Read a UTF-8 JSON object from disk.

    This helper is intentionally tiny but centralizes error messages and future
    schema checks for evaluation inputs.
    """

    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: expected top-level JSON object")
    return payload
