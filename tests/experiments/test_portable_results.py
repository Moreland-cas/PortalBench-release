"""Relocation tests exercise saved artifacts without the originating workspace."""
import json
import shutil
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from pbench.cli.run_suite import parse_args
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.experiments import batch, results, scheduler
from pbench.experiments.provenance import save_manifest
from pbench.experiments.recorder import RunRecorder
from pbench.experiments.registry import data_dir_for
from pbench.experiments.run_config import load_experiment_config
from pbench.maps.core.map_spec import load_map_spec, map_identity_from_yaml
from pbench.paths import metadata_without_absolute_paths, relative_reference
from pbench.tools.supervise_baseline.replay import ReplayState


def assert_no_absolute_paths(value):
    if isinstance(value, dict):
        for item in value.values():
            assert_no_absolute_paths(item)
    elif isinstance(value, list):
        for item in value:
            assert_no_absolute_paths(item)
    elif isinstance(value, str):
        assert not value.startswith("/"), value
        assert not Path(value).is_absolute(), value
        assert not PureWindowsPath(value).is_absolute(), value


def test_new_batch_can_move_and_re_evaluate_without_original_workspace(tmp_path, monkeypatch):
    from tests.support.batch import make_batch
    origin = tmp_path / "machine-a"
    source_dir, source_meta = make_batch(origin / "fixture", 1)
    specs = origin / "specs"
    specs.mkdir()
    shutil.copyfile(source_meta["maps"][0]["map_path"], specs / "map_0.yaml")
    runtime = origin / "runtime.yaml"
    runtime.write_text(yaml.safe_dump({"runtime": {"game_folder": str(origin / "game"),
                                                 "display_backend": "xvfb"}}), encoding="utf-8")
    monkeypatch.setattr(batch, "SPECS_DIR", specs)
    monkeypatch.setattr(scheduler, "preflight", lambda *a, **kw: [])

    def run_jobs(configs, names, **kwargs):
        assert kwargs["runtime_config_path"] == runtime
        for config_path in configs:
            config = load_experiment_config(config_path)
            run = config_path.parent
            map_id = map_identity_from_yaml(config.environment.map_yaml)[0]
            spec = load_map_spec(map_id, path=config.environment.map_yaml)
            record = BenchmarkRecord(map_id=map_id, run_id=config.run.run_id,
                                     map_spec=spec, map_spec_path=config.environment.map_yaml)
            record.save_json(run / "events.json")
            assert not (run / "map.yaml").exists()
            save_manifest(run / "manifest.json", config, supervised=False, run_id=config.run.run_id)
            recorder = RunRecorder(run, config.run.run_id)
            recorder.write({"type": "run_start", "map_id": map_id, "map_yaml": str(config.environment.map_yaml)})
            recorder.write({"type": "run_end", "status": "time_limit", "stop_reason": "time_limit",
                            "model_call_count": 0, "log_path": str(run / "decisions.jsonl"),
                            "session_path": str(run / "events.json")})
            recorder.close()
            start = json.loads((run / "decisions.jsonl").read_text(encoding="utf-8").splitlines()[0])
            assert (run / start["map_yaml"]).resolve() == config.environment.map_yaml.resolve()
        return [], False, False

    monkeypatch.setattr(scheduler, "run_dynamic_suite", run_jobs)
    args = parse_args(["--track", "main", "--harness", "pbench_baseline_harness", "--model", "random",
                       "--results-root", str(origin / "results"), "--runtime-config", str(runtime)])
    assert batch.run_batch(args, resume=False, supplied=[]) == 0
    directory = next((origin / "results").iterdir())
    assert not (directory / "maps").exists()
    for root in (directory, data_dir_for(directory)):
        for path in root.rglob("*"):
            if path.suffix == ".json":
                assert_no_absolute_paths(json.loads(path.read_text(encoding="utf-8")))
            elif path.suffix == ".jsonl":
                for line in path.read_text(encoding="utf-8").splitlines():
                    assert_no_absolute_paths(json.loads(line))
    original = results.evaluate_batch(directory)
    destination = tmp_path / "machine-b"
    shutil.move(str(origin), destination)
    moved = destination / "results" / directory.name
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(batch, "SPECS_DIR", tmp_path / "missing-checkout")
    assert not origin.exists()
    assert batch.scan_batch(moved)["complete"]
    evaluated = results.evaluate_batch(moved)
    assert evaluated["summary"] == original["summary"]
    assert evaluated["runs"] == original["runs"]
    # Completed scores remain comparable when only lightweight records are copied.
    from pbench.experiments.comparison import compare_batches
    offline = tmp_path / "offline/results" / moved.name
    shutil.copytree(moved, offline)
    comparison = compare_batches(moved, offline)
    assert comparison["n_maps"] == 1
    assert all(delta == 0 for delta in comparison["right_minus_left"].values())
    # Re-evaluation uses the current repository fixture even when the original
    # machine's YAML path is unavailable.
    local_specs = tmp_path / "target-checkout/specs"
    local_specs.parent.mkdir()
    shutil.move(str(destination / "specs"), local_specs)
    assert batch.scan_batch(moved)["complete"]
    assert results.evaluate_batch(moved)["summary"] == original["summary"]
    with pytest.raises(FileNotFoundError):
        batch.verify_resume(moved, batch.read_json(moved / "experiment.json"))
    # Resume resolves missing source references against the target checkout.
    monkeypatch.setattr(batch, "SPECS_DIR", local_specs)
    assert batch.verify_resume(moved, batch.read_json(moved / "experiment.json"))[1] == [local_specs / "map_0.yaml"]


def test_saved_image_replays_after_run_directory_moves(tmp_path, monkeypatch):
    origin = tmp_path / "machine-a/run"
    origin.mkdir(parents=True)
    recorder = RunRecorder(origin, "portable")
    image = recorder.save_image(SimpleNamespace(image=np.zeros((4, 6, 3), dtype=np.uint8), life_id=0, env_step=0))
    recorder.write({"type": "observation", "env_step": 0, "agent_step": 0,
                    "life_id": 0, "obs_path": image})
    recorder.close()
    saved = json.loads((origin / "decisions.jsonl").read_text(encoding="utf-8"))
    assert saved["obs_path"] == "rgb_images/life000_step000000.jpg"
    moved = tmp_path / "machine-b/run"
    moved.parent.mkdir()
    shutil.move(str(origin), moved)
    monkeypatch.chdir(tmp_path)
    state = ReplayState(moved)
    state.history()
    assert state.observation_image("0:0").startswith(bytes([137, 80, 78, 71]))


def test_metadata_handles_both_platforms_and_keeps_urls():
    value = {"posix": "/home/alice/game", "windows": "C:/Users/alice/game",
             "url": "https://example.com/v1", "nested": ["//server/share/game"]}
    portable = metadata_without_absolute_paths(value)
    assert portable == {"posix": "game", "windows": "game", "url": value["url"], "nested": ["game"]}


def test_cross_drive_reference_does_not_silently_write_absolute_path(tmp_path, monkeypatch):
    monkeypatch.setattr("pbench.paths.os.path.relpath", lambda *args: (_ for _ in ()).throw(ValueError("different drives")))
    with pytest.raises(ValueError, match="junction"):
        relative_reference(tmp_path / "data", tmp_path / "results")


def test_worker_uses_current_machine_runtime_without_archiving_location(tmp_path, monkeypatch):
    from dataclasses import replace
    from tests.experiments.test_scheduler import _job, _patch_worker_stack
    from pbench.env import parallel
    runtime_path = tmp_path / "configs/runtime.yaml"
    runtime = SimpleNamespace(close=lambda: None)
    _patch_worker_stack(monkeypatch, runtime=runtime, experiment=lambda rt, cfg: {"status": "completed"})
    loaded = []
    def load(path):
        loaded.append(path)
        return {"runtime": {"game_folder": "../game"}}
    monkeypatch.setattr("pbench.experiments.runtime_factory.load_yaml_mapping", load)
    captured = []
    monkeypatch.setattr(parallel, "make_runtime", lambda cfg, slot: (captured.append(cfg) or (lambda: runtime)))
    entry = scheduler._run_job(replace(_job(), runtime_config_path=str(runtime_path)))
    assert entry["error"] is None
    assert loaded == [runtime_path]
    assert captured[0].game_folder == str((tmp_path / "game").resolve())


def test_timing_references_survive_resume_and_relocation(tmp_path):
    origin = tmp_path / "machine-a"
    origin.mkdir()
    path = origin / "timing.json"
    log = scheduler.TimingLog.create(path, suite="suite", arm="parallel", workers=1)
    log.add({"run_dir": str(origin / "maps/m/attempt-001")}, 1)
    assert json.loads(path.read_text())["runs"][0]["run_dir"] == "maps/m/attempt-001"
    moved = tmp_path / "machine-b"
    shutil.move(str(origin), moved)
    resumed = scheduler.TimingLog.resume(moved / "timing.json", suite="suite", arm="parallel", workers=1)
    resumed.flush(2)
    assert json.loads((moved / "timing.json").read_text())["runs"][0]["run_dir"] == "maps/m/attempt-001"


def test_worker_runtime_snapshot_does_not_reread_local_file(tmp_path, monkeypatch):
    from dataclasses import replace
    from tests.experiments.test_scheduler import _job, _patch_worker_stack
    from pbench.env import parallel
    runtime = SimpleNamespace(close=lambda: None)
    _patch_worker_stack(monkeypatch, runtime=runtime, experiment=lambda rt, cfg: {"status": "completed"})
    monkeypatch.setattr("pbench.experiments.runtime_factory.load_yaml_mapping",
                        lambda path: pytest.fail("worker must use invocation's in-memory snapshot"))
    captured = []
    monkeypatch.setattr(parallel, "make_runtime", lambda cfg, slot: (captured.append(cfg) or (lambda: runtime)))
    settings = {"game_folder": str(tmp_path / "game"), "display_backend": "xvfb"}
    entry = scheduler._run_job(replace(_job(), runtime_settings=settings))
    assert entry["error"] is None
    assert captured[0].game_folder == str(tmp_path / "game")
