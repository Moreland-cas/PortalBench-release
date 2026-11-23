"""Lightweight run discovery; never scan image or perception directories."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pbench.paths import resolve_reference, source_checkout


NORMAL_END_STATUSES = frozenset({
    "completed", "time_limit", "interaction_limit", "decision_limit", "model_call_limit",
})

def default_data_root() -> Path:
    return (source_checkout() or Path.cwd()) / "data"


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {} if default is None else default


def signature(path: Path):
    try:
        stat = path.stat()
        return [stat.st_mtime_ns, stat.st_size]
    except OSError:
        return None


class RunIndex:
    def __init__(self, data_root: Path, *, include_abnormal: bool = False):
        # Keep the lexical path: batch locators are relative to the data alias.
        self.root = data_root.expanduser().absolute()
        self.cache_path = self.root / "cache" / "trajectory_explorer" / "index-v3.json"
        self.include_abnormal = include_abnormal
        self.excluded_runs = 0
        self.paths: dict[str, Path] = {}
        self.thumbnails: dict[str, Path] = {}
        self.rows: list[dict] = []
        self.warnings: list[str] = []

    def refresh(self):
        previous = read_json(self.cache_path)
        cached = {}
        rows, paths, thumbnails, warnings = [], {}, {}, []
        thumbnail_paths = {}
        excluded_runs = 0
        runs_root = self.root / "run_data"
        if not runs_root.is_dir():
            warnings.append(f"Run directory does not exist: {runs_root}")
        for batch in sorted(runs_root.iterdir() if runs_root.is_dir() else []):
            if not batch.is_dir() or not (batch / "maps").is_dir():
                continue
            locator = read_json(batch / "batch.json")
            records_dir = resolve_reference(locator.get("records_dir", f"../../../results/{batch.name}"), batch)
            # Local data copies may retain a locator from a different mount layout.
            if not (records_dir / "experiment.json").is_file():
                candidates = [self.root / "results" / batch.name, self.root.parent / "results" / batch.name]
                records_dir = next((p for p in candidates if (p / "experiment.json").is_file()), records_dir)
            meta = read_json(records_dir / "experiment.json")
            results = read_json(records_dir / "results.json")
            summaries = {r["run_id"]: r for r in results.get("runs", []) if r.get("run_id")}
            batch_stamp = [signature(records_dir / f) for f in ("experiment.json", "results.json")]
            if not meta:
                warnings.append(f"{batch.name}: experiment metadata unavailable; unknown conditions remain blank.")
            for map_dir in sorted((batch / "maps").iterdir()):
                if not map_dir.is_dir():
                    continue
                for attempt_dir in sorted(map_dir.glob("attempt-*")):
                    log = attempt_dir / "decisions.jsonl"
                    if not log.is_file():
                        continue
                    key = hashlib.sha256(f"{batch.name}/{map_dir.name}/{attempt_dir.name}".encode()).hexdigest()[:24]
                    files = [attempt_dir / f for f in ("manifest.json", "record.json", "attempt.json", "decisions.jsonl")]
                    stamp = [signature(p) for p in files] + batch_stamp
                    old = previous.get(key, {})
                    if old.get("stamp") == stamp:
                        row = old["row"]
                    else:
                        manifest, record, attempt = (read_json(attempt_dir / f) for f in ("manifest.json", "record.json", "attempt.json"))
                        invocation_id = manifest.get("invocation_id", attempt.get("invocation_id"))
                        revision = meta.get("execution_revisions", {}).get(invocation_id, meta)
                        config = revision.get("config", manifest.get("experiment", {}))
                        model = config.get("agent", {}).get("settings", {}).get("model", {})
                        outcome = record.get("outcome") or {}
                        run_id = manifest.get("run_id", record.get("run_id", attempt.get("run_id")))
                        summary = summaries.get(run_id, {})
                        component = revision.get("components", {}).get("track", {})
                        track = component.get("name", config.get("track", "unknown"))
                        if isinstance(track, dict):
                            track = track.get("name", "unknown")
                        row = {
                            "id": key, "run_id": run_id, "batch": batch.name,
                            "batch_name": meta.get("name", batch.name),
                            "map": map_dir.name.replace("_", "/", 1), "attempt": attempt_dir.name,
                            "track": str(track).removesuffix(".yaml"), "model": model.get("name", "unknown"),
                            "effort": model.get("reasoning_effort", "unknown"),
                            "status": summary.get("status", outcome.get("status", record.get("state", "unknown"))),
                            "completed": summary.get("completed", outcome.get("completed")),
                            "progress_prefix": summary.get("progress_prefix"), "progress_total": summary.get("progress_total"),
                            "decisions": summary.get("decisions", outcome.get("model_call_count")),
                            "game_seconds": summary.get("game_time_seconds"),
                            "wall_seconds": summary.get("wall_s", outcome.get("wall_elapsed_seconds")),
                            "api_seconds": summary.get("api_s", outcome.get("model_api_seconds")),
                            "cost": summary.get("cost_usd"), "tokens": summary.get("prompt_tokens"),
                            "created_at": record.get("started_at", record.get("created_at")),
                            "has_summary": bool(summary),
                        }
                        row["normal_end"] = (
                            row["status"] in NORMAL_END_STATUSES
                            and not (summary.get("persistence_error") or outcome.get("persistence_error") or outcome.get("error"))
                            and summary.get("run_end_present") is not False
                            and outcome.get("run_end_present") is not False
                        )
                    # Cache lightweight metadata for both modes, but do not expose
                    # excluded runs or resolve any of their images/trajectories.
                    cached[key] = {"stamp": stamp, "row": row}
                    if not self.include_abnormal and not row["normal_end"]:
                        excluded_runs += 1
                        continue
                    paths[key] = attempt_dir
                    workshop = row["map"].split("/")[0]
                    if workshop not in thumbnail_paths:
                        thumbs = sorted((self.root / "pbench_maps" / workshop).glob("thumb*"))
                        thumbnail_paths[workshop] = next((p for p in thumbs if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}), None)
                    thumb = thumbnail_paths[workshop]
                    if thumb:
                        thumbnails[workshop] = thumb
                    row["thumbnail"] = f"/api/thumbnail/{workshop}" if thumb else None
                    rows.append(row)
                    cached[key] = {"stamp": stamp, "row": row}
        self.rows, self.paths, self.thumbnails, self.warnings = rows, paths, thumbnails, warnings
        self.excluded_runs = excluded_runs
        try:
            from pbench.io import atomic_write_json
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.cache_path, cached)
        except OSError:
            self.warnings.append("Index cache is unavailable; browsing still works without it.")
        return self.payload()

    def payload(self):
        return {"runs": self.rows, "warnings": self.warnings, "data_root": str(self.root),
                "excluded_runs": self.excluded_runs, "include_abnormal": self.include_abnormal}

    def row(self, key):
        return next(r for r in self.rows if r["id"] == key)
