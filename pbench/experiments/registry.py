"""Batch records under results/ and machine-local artifacts under data/run_data/.

experiment.json freezes complete resolved conditions and map selection.
results.json stores a complete evaluated snapshot; lists scan batch records directly.
Only batch_version=1 records are supported; there is no legacy adoption path.
"""
from __future__ import annotations

import json
from contextlib import ExitStack
import shutil
import time
from pathlib import Path
from typing import Any

from pbench.io import atomic_write_json

DATA_ROOT_NAME = "data/run_data"
META_NAME = "experiment.json"
RESULTS_NAME = "results.json"
PRUNED_NAME = "pruned.json"


def _read_json(path: str | Path) -> dict[str, Any] | None:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def data_dir_for(suite_dir: str | Path) -> Path:
    """The machine-local data directory sharing this experiment's id.

    ``results/<id>`` records live under the runs root; the heavy artifacts live
    under the sibling ``data/run_data/<id>`` root (``<runs-root>/../data/run_data``),
    which never enters git.
    """
    suite_dir = Path(suite_dir)
    return suite_dir.parent.parent / DATA_ROOT_NAME / suite_dir.name


# --------------------------------------------------------------- meta record


def read_meta(suite_dir: str | Path) -> dict[str, Any] | None:
    meta = _read_json(Path(suite_dir) / META_NAME)
    if meta is not None and meta.get("batch_version") != 1:
        raise ValueError(f"unsupported experiment format at {suite_dir}; only batch_version=1 is supported")
    return meta


def write_meta(suite_dir: str | Path, meta: dict[str, Any]) -> dict[str, Any]:
    meta = dict(meta)
    if meta.get("batch_version") != 1:
        raise ValueError("only batch_version=1 records can be written")
    meta.setdefault("id", Path(suite_dir).name)
    atomic_write_json(Path(suite_dir) / META_NAME, meta)
    return meta


def update_meta(suite_dir: str | Path, **fields: Any) -> dict[str, Any]:
    meta = read_meta(suite_dir) or {}
    meta.update(fields)
    return write_meta(suite_dir, meta)


def set_purpose(suite_dir: str | Path, text: str) -> dict[str, Any]:
    return update_meta(suite_dir, purpose=text, purpose_updated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))


# --------------------------------------------------------------- batch rows


def row_for(suite_dir: str | Path) -> dict[str, Any] | None:
    """List row with identity, label, creation time and host from the experiment record."""
    meta = read_meta(suite_dir)
    if meta is None:
        return None
    return {
        "id": Path(suite_dir).name,
        "name": meta.get("name"),
        "host": meta.get("host"),
        "created_at": meta.get("created_at"),
        "purpose": meta.get("purpose"),
    }


def iter_experiment_dirs(runs_root: str | Path | None = None) -> list[Path]:
    """Batch record directories containing experiment.json."""
    root = Path(runs_root) if runs_root is not None else default_results_root()
    if not root.is_dir():
        return []
    return sorted(
        entry
        for entry in root.iterdir()
        if entry.is_dir()
        and (entry / META_NAME).is_file()
    )


def list_batches(runs_root: str | Path | None = None) -> list[dict[str, Any]]:
    """Read current metadata directly; no local index or refresh step."""
    rows = [row for directory in iter_experiment_dirs(runs_root)
            if (row := row_for(directory)) is not None]
    return sorted(rows, key=lambda row: (row.get("created_at") or "", row["id"]))


# ----------------------------------------------------------- suite evaluation


def _data_roots(suite_dir: Path) -> list[Path]:
    """Directories that may hold this batch's map attempts.

    The canonical sibling ``data/run_data/<id>`` plus whatever the meta records
    as ``data_root`` (an archive moved to another disk).
    """
    suite_dir = Path(suite_dir).absolute()
    roots = []
    meta = read_meta(suite_dir) or {}
    extra = meta.get("data_root")
    if extra:
        extra = Path(extra).expanduser()
        if not extra.is_absolute():
            from pbench.paths import resolve_reference
            extra = resolve_reference(extra, suite_dir)
        if extra.is_dir():
            roots.append(extra.absolute())
    roots.append(data_dir_for(suite_dir))
    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


# ---------------------------------------------------------------- data pruning


def _dir_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _dir_size_human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}TB"


def prune_data(
    batch_ids: list[str], *, runs_root: str | Path | None = None,
) -> dict[str, int]:
    """Remove map attempts of explicitly named, inactive batches; retain records."""
    from pbench.experiments.batch import batch_lock, scan_batch

    records_root = Path(runs_root) if runs_root is not None else default_results_root()
    plans = []
    for batch_id in dict.fromkeys(batch_ids):
        if Path(batch_id).name != batch_id or batch_id in {".", ".."}:
            raise ValueError("batch id must be a single directory name")
        directory = records_root / batch_id
        if read_meta(directory) is None:
            raise ValueError(f"no batch record for {batch_id}")
        for data_root in _data_roots(directory):
            maps = data_root / "maps"
            if maps.exists():
                # Resolve and verify the exact recursive-removal target first.
                if maps.is_symlink() or maps.resolve().parent != data_root.resolve():
                    raise ValueError(f"map artifacts point outside their data root: {maps}")
                plans.append((directory, data_root, maps))
    total = 0
    pruned = set()
    with ExitStack() as locks:
        # Acquire every ownership lock before deleting anything. Active or
        # unconfirmed remote owners prevent pruning, including across roots.
        for _, data_root, _ in plans:
            locks.enter_context(batch_lock(data_root, confirm_stopped=False))
        for directory, _, maps in plans:
            size = _dir_size(maps)
            shutil.rmtree(maps)
            total += size
            pruned.add(directory)
            atomic_write_json(directory / PRUNED_NAME, {
                "deleted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "note": "map attempts pruned; batch records and evaluated results retained",
            })
        for directory in pruned:
            scan_batch(directory)
    return {"pruned": len(pruned), "freed_bytes": total}


# --------------------------------------------------------------- CLI views


def default_results_root() -> Path:
    """Writable experiment records belong to the caller's workspace."""
    return Path.cwd() / "results"
