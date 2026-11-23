"""Add a defensive output limit to an inactive batch without rewriting runs."""
from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import socket

from pbench.experiments.provenance import source_identity
from pbench.experiments.registry import _data_roots, read_meta
from pbench.experiments.storage import batch_conditions
from pbench.io import atomic_write_json, load_json
from pbench.io.locking import file_lock


def set_output_limit(directory: Path, max_tokens: int, *, dry_run: bool = False) -> dict:
    """A single, explicit null -> cap transition; only experiment.json is changed.

    Original invocation IDs and a small inverse patch preserve earlier settings.
    """
    from pbench.experiments.batch import scan_batch
    from pbench.experiments.results import iter_run_records
    from pbench.experiments.runtime_control import process_alive

    if type(max_tokens) is not int or max_tokens <= 0:
        raise ValueError("max_tokens must be a positive integer")
    directory = Path(directory).absolute()
    with ExitStack() as locks:
        for root in sorted(_data_roots(directory)):
            root.mkdir(parents=True, exist_ok=True)
            if not locks.enter_context(file_lock(root / "owner.lock")):
                raise ValueError("batch is active; wait for its current invocation to stop")
            owner_path = root / "active.json"
            if owner_path.exists():
                owner = load_json(owner_path)
                if (owner.get("host") != socket.gethostname() or process_alive(owner)
                        or any(process_alive(w) for w in owner.get("workers", []))):
                    raise ValueError("batch has a live or unconfirmed remote owner")
        meta = read_meta(directory)
        if meta is None:
            raise ValueError(f"no batch record at {directory}")
        batch_conditions(meta)
        model = meta["config"]["agent"]["settings"]["model"]
        if model.get("max_tokens") == max_tokens and "output_limit_compatibility" in meta:
            return {"id": meta["id"], "changed": False, "max_tokens": max_tokens}
        if model.get("max_tokens") is not None or "output_limit_compatibility" in meta:
            raise ValueError("only one transition from an unset output limit is supported")
        before = scan_batch(directory, meta, persist=False)
        if before["lifecycle"] in {"running", "stopping"}:
            raise ValueError("batch must be inactive before changing its output limit")
        # Preserve already scored normal generations under the new cap.
        for selected in before["selection"].values():
            run = (directory / selected["run_dir"]).resolve()
            for response in iter_run_records(run, record_type="model_response"):
                if response.get("finish_reason") == "stop":
                    tokens = (response.get("usage") or {}).get("completion_tokens")
                    if not isinstance(tokens, (int, float)) or tokens >= max_tokens:
                        raise ValueError("a selected normal response is unmeasured or reaches the proposed limit")
        updated = deepcopy(meta)
        updated["config"]["agent"]["settings"]["model"]["max_tokens"] = max_tokens
        updated["source"] = source_identity()
        updated["output_limit_compatibility"] = {
            "version": 1, "previous_max_tokens": None,
            "previous_invocation_ids": sorted(p.stem for p in (directory / "invocations").glob("*.json")),
            "previous_source": meta["source"],
            "applied_at": datetime.now(timezone.utc).isoformat(),
        }
        batch_conditions(updated)
        after = scan_batch(directory, updated, persist=False)
        if after["selection"] != before["selection"] or after["counts"] != before["counts"]:
            raise ValueError("output limit migration would change attempt validity or selection")
        if not dry_run:
            if load_json(directory / "experiment.json") != meta:
                raise ValueError("batch metadata changed during output limit validation")
            atomic_write_json(directory / "experiment.json", updated)
        return {"id": meta["id"], "changed": not dry_run, "dry_run": dry_run,
                "max_tokens": max_tokens, "preserved_valid": before["counts"]["valid"]}
