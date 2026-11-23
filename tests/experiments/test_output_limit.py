"""Output limit migration preserves historical runs and execution identities."""
from copy import deepcopy
import json
import os
import socket

import psutil
import pytest

from pbench.experiments.batch import scan_batch
from pbench.experiments.output_limit import set_output_limit
from pbench.experiments.provenance import manifest_experiment
from pbench.experiments.registry import data_dir_for
from pbench.experiments.storage import batch_conditions
from pbench.io import atomic_write_json, load_json
from tests.support.batch import make_batch, make_attempt


def migrate(monkeypatch, directory, **kwargs):
    monkeypatch.setattr("pbench.experiments.output_limit.source_identity",
                        lambda: {"source_sha256": "guardrail-code"})
    return set_output_limit(directory, 32768, **kwargs)


def test_old_and_new_attempts_merge_without_rewriting_old_artifacts(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path)
    old, _ = make_attempt(directory, meta, 0)
    before = scan_batch(directory)
    raw = {p: p.read_bytes() for p in old.iterdir() if p.is_file()}
    result = migrate(monkeypatch, directory)
    updated = load_json(directory / "experiment.json")
    assert result["preserved_valid"] == 1
    assert updated["output_limit_compatibility"]["previous_invocation_ids"] == ["fixture-1"]
    assert updated["config"]["agent"]["settings"]["model"]["max_tokens"] == 32768
    assert scan_batch(directory)["selection"] == before["selection"]
    historical = manifest_experiment(load_json(old / "manifest.json"), old, records_dir=directory)
    assert historical["agent"]["settings"]["model"]["max_tokens"] is None
    from pbench.experiments.run_config import load_experiment_config
    assert load_experiment_config(old / "attempt.json").agent.settings["model"]["max_tokens"] is None
    from pbench.experiments.batch import verify_resume
    monkeypatch.setattr("pbench.experiments.batch.source_identity", lambda: updated["source"])
    monkeypatch.setattr("pbench.experiments.batch.profile_identity", lambda: updated["benchmark_profile"])
    resume_settings, _ = verify_resume(directory, updated)
    assert resume_settings["agent"]["settings"]["model"]["max_tokens"] == 32768
    make_attempt(directory, updated, 1, number=2)
    merged = scan_batch(directory)
    assert merged["complete"] and merged["counts"]["valid"] == 2
    assert {p: p.read_bytes() for p in raw} == raw
    assert migrate(monkeypatch, directory)["changed"] is False


def test_dry_run_changes_no_metadata_or_attempts(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, count=1)
    old, _ = make_attempt(directory, meta, 0)
    paths = [directory / "experiment.json", *old.iterdir()]
    before = {p: p.read_bytes() for p in paths if p.is_file()}
    result = migrate(monkeypatch, directory, dry_run=True)
    assert result["dry_run"] and not result["changed"]
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("remote", [False, True])
def test_live_or_unconfirmed_owner_blocks_migration(tmp_path, monkeypatch, remote):
    directory, _ = make_batch(tmp_path)
    root = data_dir_for(directory)
    atomic_write_json(root / "active.json", {
        "host": "remote-host" if remote else socket.gethostname(),
        "pid": os.getpid(), "process_started": psutil.Process().create_time(), "workers": []})
    before = (directory / "experiment.json").read_bytes()
    with pytest.raises(ValueError, match="owner"):
        migrate(monkeypatch, directory)
    assert (directory / "experiment.json").read_bytes() == before


def test_cap_bridge_resolves_original_invocations_without_hashes(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, count=1)
    old, _ = make_attempt(directory, meta, 0)
    migrate(monkeypatch, directory)
    updated = load_json(directory / "experiment.json")
    tampered = deepcopy(updated)
    tampered["config"]["agent"]["settings"]["model"]["temperature"] = 0.123
    assert batch_conditions(tampered) == tampered["config"]
    manifest = load_json(old / "manifest.json")
    manifest["source"] = updated["source"]
    atomic_write_json(old / "manifest.json", manifest)
    state = scan_batch(directory)
    assert state["counts"]["valid"] == 1
    assert manifest_experiment(manifest, old)["agent"]["settings"]["model"]["max_tokens"] is None


def test_cap_cannot_reclassify_existing_normal_output(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, count=1)
    old, _ = make_attempt(directory, meta, 0)
    path = old / "decisions.jsonl"
    records = [json.loads(line) for line in path.read_text().splitlines()]
    records.insert(1, {"type": "model_response", "run_id": records[0]["run_id"],
                       "finish_reason": "stop", "usage": {"completion_tokens": 32768}})
    records[-1]["model_call_count"] = 1
    path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding="utf-8")
    before = (directory / "experiment.json").read_bytes()
    with pytest.raises(ValueError, match="reaches the proposed limit"):
        migrate(monkeypatch, directory)
    assert (directory / "experiment.json").read_bytes() == before


@pytest.mark.parametrize("mixed_revisions", [False, True])
def test_results_accept_cap_only_migration(tmp_path, monkeypatch, mixed_revisions):
    from pbench.experiments.results import evaluate_batch

    directory, meta = make_batch(tmp_path, count=2 if mixed_revisions else 1)
    make_attempt(directory, meta, 0)
    if not mixed_revisions:
        evaluate_batch(directory)
        previous_results = (directory / "results.json").read_bytes()
    migrate(monkeypatch, directory)
    if mixed_revisions:
        make_attempt(directory, load_json(directory / "experiment.json"), 1, number=2)
        payload = evaluate_batch(directory)
        assert payload["complete"] and len(payload["runs"]) == 2
        assert len({r["provenance"]["invocation_id"] for r in payload["runs"]}) == 2
    else:
        assert (directory / "results.json").read_bytes() == previous_results
    saved = load_json(directory / "results.json")
    assert saved["complete"] and len(saved["runs"]) == len(meta["maps"])
