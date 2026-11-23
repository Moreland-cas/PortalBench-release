"""Persisted batch fixtures shared by lifecycle and management tests."""
import json
import uuid
from pathlib import Path

import yaml

from pbench.experiments.run_config import load_experiment_config
from pbench.experiments.provenance import public_settings, scientific_settings
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.experiments import batch
from pbench.experiments.composition import compose
from pbench.experiments.batch_config import dump_config, render_batch_config
from pbench.experiments.registry import data_dir_for, write_meta

REPOSITORY_MAPS = None  # Set by the temporary repository fixture.

def make_batch(tmp_path, count=2):
    directory = tmp_path / "results" / "demo"
    directory.mkdir(parents=True)
    template, _, _ = compose("main", "pbench_baseline_harness", "random")
    runtime = tmp_path / "runtime.yaml"
    runtime.write_text("runtime: {}\n", encoding="utf-8")
    maps = []
    for i in range(count):
        path = tmp_path / f"map_{i}.yaml"
        path.write_text(yaml.safe_dump({"map_id": f"map_{i}",
            "entities": {"exit": {"targetname": "exit-door", "classname": "prop_testchamber_door"}},
            "progress": [{"index": 1, "id": "p1", "predicate": "(exit, HasPlayerPassed)"}]}),
                        encoding="utf-8")
        maps.append({"map": path.name, "map_path": str(path)})
        if REPOSITORY_MAPS is not None:
            REPOSITORY_MAPS.mkdir(exist_ok=True)
            (REPOSITORY_MAPS / path.name).write_bytes(path.read_bytes())
    config_path = tmp_path / "config.yaml"
    config_path.write_text(dump_config(render_batch_config(template, runtime_config=runtime,
        map_yaml=Path(maps[0]["map_path"]), time_limit=300, max_model_calls=300,
        output_dir=tmp_path)), encoding="utf-8")
    meta = {"batch_version": 1, "id": "demo", "source": {"source_sha256": "code"},
            "benchmark_profile": {"version": "test"}, "time_limit_seconds": 300,
            "max_model_calls": 300, "components": {},
            "config": scientific_settings(load_experiment_config(config_path)),
            "maps": maps}
    write_meta(directory, meta)
    return directory, meta


def make_attempt(directory, meta, index, number=1, stop="time_limit"):
    item = meta["maps"][index]
    attempt = data_dir_for(directory) / "maps" / Path(item["map"]).stem / f"attempt-{number:03d}"
    config = attempt / "attempt.json"
    attempt.resolve().mkdir(parents=True)
    from pbench.experiments.storage import write_locator
    write_locator(data_dir_for(directory), directory, meta["id"])
    invocation_id = f"fixture-{number}"
    invocation_path = directory / "invocations" / f"{invocation_id}.json"
    if not invocation_path.exists():
        batch.atomic_write_json(invocation_path, {"id": invocation_id, "batch_id": meta["id"],
            "runtime": {}, "maps": [m["map"] for m in meta["maps"]]})
    run_id = uuid.uuid4().hex
    batch.atomic_write_json(config, {"batch_id": meta["id"], "invocation_id": invocation_id,
        "map": item["map"],
        "map_path": item["map_path"], "run_id": run_id})
    batch.atomic_write_json(attempt / "record.json", {"state": "finished",
        "run_id": run_id})
    run = attempt
    run.mkdir(exist_ok=True)
    map_id = Path(item["map"]).stem
    from pbench.maps.core.map_spec import load_map_spec
    spec = load_map_spec(map_id, item["map_path"])
    BenchmarkRecord(map_id=map_id, run_id=run_id, map_spec=spec).save_json(run / "events.json")
    records = [{"type": "run_start", "run_id": run_id, "map_id": map_id, "max_model_calls": 300},
               {"type": "run_end", "run_id": run_id, "stop_reason": stop, "status": stop, "model_call_count": 0}]
    (run / "decisions.jsonl").write_text("".join(json.dumps(x) + "\n" for x in records), encoding="utf-8")
    from pbench.experiments.provenance import save_manifest
    from unittest.mock import patch
    with patch("pbench.experiments.provenance.source_identity", return_value=meta["source"]), \
         patch("pbench.experiments.provenance.profile_identity", return_value=meta["benchmark_profile"]):
        save_manifest(run / "manifest.json", load_experiment_config(config), supervised=False, run_id=run_id)
    manifest = batch.read_json(run / "manifest.json")
    manifest.update(source=meta["source"], benchmark_profile=meta["benchmark_profile"])
    batch.atomic_write_json(run / "manifest.json", manifest)
    return attempt, run
