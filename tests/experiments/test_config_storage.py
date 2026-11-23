"""Frozen batch conditions and per-invocation runtime integrity."""
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import pytest
from pbench.experiments import batch, results
from pbench.experiments.provenance import manifest_experiment, scientific_settings
from pbench.experiments.registry import data_dir_for, prune_data
from pbench.experiments.run_config import load_experiment_config
from tests.support.batch import make_batch, make_attempt


def test_maps_and_retries_share_conditions_and_runtime(tmp_path):
    directory, meta = make_batch(tmp_path, 2)
    attempts = [make_attempt(directory, meta, i, n)[0] for i, n in [(0, 1), (0, 2), (1, 1)]]
    for attempt in attempts:
        value = batch.read_json(attempt / "attempt.json")
        assert set(value) == {"batch_id", "invocation_id", "map", "map_path", "run_id"}
        assert not (attempt / "config").exists()
        manifest = batch.read_json(attempt / "manifest.json")
        assert "experiment" not in manifest and "runtime" not in manifest
        assert scientific_settings(load_experiment_config(attempt / "attempt.json")) == meta["config"]
    assert not (directory / "configs").exists()
    assert not (directory / "config-template.yaml").exists()
    assert len(list((directory / "invocations").glob("*.json"))) == 2
    assert batch.scan_batch(directory)["complete"]


@pytest.mark.parametrize("damage", ["config", "invocation", "missing"])
def test_shared_artifact_damage_rejects_attempts(tmp_path, damage):
    directory, meta = make_batch(tmp_path, 2)
    for index in range(2):
        make_attempt(directory, meta, index)
    target = directory / "invocations/fixture-1.json"
    if damage == "config":
        meta["config"]["run"]["time_limit_seconds"] = 999
        batch.atomic_write_json(directory / "experiment.json", meta)
    elif damage == "missing":
        target.unlink()
    else:
        target.write_text("{}", encoding="utf-8")
    state = batch.scan_batch(directory)
    assert not state["complete"] and state["counts"]["error"] == 2


@pytest.mark.parametrize("damage", ["config", "missing_invocation", "record_identity", "missing_map"])
def test_runtime_integrity_failures_are_distinct_from_missing_map(tmp_path, damage):
    from pbench.experiments.supervision import RunIntegrityError
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    if damage == "config":
        meta["config"]["run"]["time_limit_seconds"] = 999
        batch.atomic_write_json(directory / "experiment.json", meta)
    elif damage == "missing_invocation":
        (directory / "invocations/fixture-1.json").unlink()
    elif damage == "record_identity":
        record = batch.read_json(attempt / "record.json")
        record["run_id"] = "wrong"
        batch.atomic_write_json(attempt / "record.json", record)
    else:
        (directory / meta["maps"][0]["map_path"]).unlink()
    expected = FileNotFoundError if damage == "missing_map" else RunIntegrityError
    with pytest.raises(expected):
        load_experiment_config(attempt / "attempt.json")


def test_exported_results_are_self_contained_after_pruning(tmp_path):
    directory, meta = make_batch(tmp_path, 2)
    for index in range(2):
        make_attempt(directory, meta, index)
    payload = results.evaluate_batch(directory)
    assert payload["schema_version"] == 3
    assert payload["experiment"] == meta["config"]
    assert len(payload["invocations"]) == 1
    for row in payload["runs"]:
        assert row["provenance"]["invocation_id"] in payload["invocations"]
    prune_data(["demo"], runs_root=directory.parent)
    assert json.loads((directory / "results.json").read_text())["experiment"] == payload["experiment"]
    assert not (data_dir_for(directory) / "maps").exists()


def test_concurrent_workers_read_without_creating_snapshots(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        hashes = list(pool.map(lambda _: scientific_settings(load_experiment_config(attempt / "attempt.json")), range(16)))
    assert all(settings == meta["config"] for settings in hashes)
    assert not (directory / "configs").exists()


def test_separate_data_symlink_resolves_configuration_references(tmp_path):
    external = tmp_path / "ssd"
    external.mkdir()
    try:
        (tmp_path / "data").symlink_to(external, target_is_directory=True)
    except OSError as exc:
        if os.name != "nt":
            pytest.skip(f"directory symlinks unavailable: {exc}")
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(tmp_path / "data"), str(external)],
                       check=True, capture_output=True)
    try:
        directory, meta = make_batch(tmp_path, 1)
        attempt, _ = make_attempt(directory, meta, 0)
        config = load_experiment_config(attempt / "attempt.json")
        assert scientific_settings(config) == meta["config"]
        assert results.evaluate_batch(directory)["complete"]
    finally:
        # Remove only the link, so pytest's later cleanup never traverses it.
        if os.name == "nt":
            os.rmdir(tmp_path / "data")
        else:
            (tmp_path / "data").unlink()


def test_offline_evaluation_does_not_need_original_machine_inputs(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    (tmp_path / "runtime.yaml").unlink()
    (tmp_path / "map_0.yaml").unlink()
    assert manifest_experiment(batch.read_json(attempt / "manifest.json"), attempt)
    assert results.evaluate_batch(directory)["complete"]


def test_evaluation_keeps_loaded_invocation_without_publication_hash_gate(tmp_path, monkeypatch):
    import pbench.eval.evaluate_multiple as evaluator
    directory, meta = make_batch(tmp_path, 1)
    make_attempt(directory, meta, 0)
    evaluate = evaluator.evaluate_multiple_runs
    def change_after_read(*args, **kwargs):
        result = evaluate(*args, **kwargs)
        (directory / "invocations/fixture-1.json").write_text("{}", encoding="utf-8")
        return result
    monkeypatch.setattr(evaluator, "evaluate_multiple_runs", change_after_read)
    payload = results.evaluate_batch(directory)
    assert payload["complete"]
    assert payload["invocations"]["fixture-1"]["id"] == "fixture-1"


def test_hash_metadata_does_not_block_worker_loading_or_evaluation(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    meta["config"]["agent"]["settings"]["model"]["temperature"] = 0.125
    batch.atomic_write_json(directory / "experiment.json", meta)
    invocation_path = directory / "invocations/fixture-1.json"
    invocation = batch.read_json(invocation_path)
    invocation["runtime"]["console_connect_timeout"] = 42
    batch.atomic_write_json(invocation_path, invocation)
    for filename in ("attempt.json", "record.json", "manifest.json"):
        path = attempt / filename
        value = batch.read_json(path)
        for key in value.keys() & {"config_sha256", "scientific_config_sha256", "invocation_sha256", "map_file_sha256"}:
            value[key] = "stale-audit-hash"
        batch.atomic_write_json(path, value)
    loaded = load_experiment_config(attempt / "attempt.json")
    assert loaded.agent.settings["model"]["temperature"] == 0.125
    assert manifest_experiment(batch.read_json(attempt / "manifest.json"), attempt) == meta["config"]
    assert batch.scan_batch(directory)["complete"]
    assert results.evaluate_batch(directory)["complete"]
