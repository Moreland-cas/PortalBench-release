"""Batch-only entry points, complete results and explicit artifact pruning."""
import json
import socket

import pytest

from pbench.cli import experiments as cli
from pbench.cli.run_suite import main
from pbench.experiments import batch, registry, results
from tests.support.batch import make_batch, make_attempt


CREATE = ["--track", "main", "--harness", "pbench_baseline_harness", "--model", "random"]


@pytest.mark.parametrize("option", [
    ["--template", "old.yaml"], ["--set", "agent_model.random=true"],
    ["--maps", "min-progress"], ["--rerun", "yes"], ["--smoke"],
    ["--time-limit", "60"], ["--max-model-calls", "20"],
])
def test_old_creation_flags_are_rejected_before_registration(tmp_path, monkeypatch, option):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        main(CREATE + option)
    assert stopped.value.code == 2
    assert not (tmp_path / "results").exists()


def test_creation_requires_explicit_components(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        main(["old-default"])
    assert stopped.value.code == 2
    assert not (tmp_path / "results").exists()


@pytest.mark.parametrize("option", [["--track", "main"], ["--model", "random"], ["--harness", "pbench_baseline_harness"]])
def test_resume_refuses_new_scientific_conditions(option):
    with pytest.raises(SystemExit) as stopped:
        main(["resume", "demo", *option])
    assert stopped.value.code == 2


def test_dry_creation_and_resume_use_one_batch_format(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pbench.experiments.scheduler.preflight", lambda *a, **k: pytest.fail("network access"))
    with pytest.raises(SystemExit) as stopped:
        main(["--name", "demo", *CREATE, "--appoint-map-number", "1", "--seed", "42", "--dry-run"])
    assert stopped.value.code == 0
    created = json.loads(capsys.readouterr().out)
    batch_id = created["batch_id"]
    import uuid
    assert uuid.UUID(batch_id).version == 4
    assert len(batch_id) == 32
    directory = tmp_path / "results" / batch_id
    frozen = (directory / "experiment.json").read_bytes()
    assert json.loads(frozen)["batch_version"] == 1
    assert json.loads(frozen)["name"] == "demo"
    with pytest.raises(SystemExit) as stopped:
        main(["resume", batch_id, "--dry-run"])
    assert stopped.value.code == 0
    assert (directory / "experiment.json").read_bytes() == frozen
    capsys.readouterr()
    cli.main(["status", batch_id, "--json"])
    assert json.loads(capsys.readouterr().out)[0]["counts"]["pending"] == len(json.loads(frozen)["maps"])


def test_legacy_records_cannot_be_adopted_or_evaluated(tmp_path):
    directory = tmp_path / "results/old"
    directory.mkdir(parents=True)
    (directory / "experiment.json").write_text('{"id":"old","maps":[]}')
    with pytest.raises(ValueError, match="only batch_version=1"):
        registry.read_meta(directory)
    with pytest.raises(ValueError, match="only batch_version=1"):
        results.evaluate_batch(directory)
    assert not (directory / "results.json").exists()
    with pytest.raises(SystemExit) as stopped:
        cli.main(["backfill"])
    assert stopped.value.code == 2


def test_results_view_rejects_legacy_or_incomplete_snapshots(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    batch.atomic_write_json(directory / "results.json", {"runs": []})
    with pytest.raises(SystemExit, match="no complete batch result"):
        cli.main(["results", "demo", "--results-root", str(directory.parent)])
    (directory / "experiment.json").write_text('{"id":"demo"}')
    batch.atomic_write_json(directory / "results.json", {"complete": True, "runs": []})
    with pytest.raises(SystemExit, match="only batch_version=1"):
        cli.main(["results", "demo", "--results-root", str(directory.parent)])


def test_nested_runs_are_not_discovered(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    nested = attempt / "native-old"
    nested.mkdir()
    for name in ("events.json", "decisions.jsonl", "manifest.json"):
        (attempt / name).rename(nested / name)
    state = batch.scan_batch(directory)
    assert not state["complete"]
    assert state["selection"] == {}
    with pytest.raises(ValueError, match="incomplete"):
        results.evaluate_batch(directory)
    assert not (directory / "results.json").exists()


def test_prune_explicit_batch_keeps_other_data_and_evaluated_snapshot(tmp_path):
    target, meta = make_batch(tmp_path / "first", 1)
    _, run = make_attempt(target, meta, 0)
    frozen = target / "experiment.json"
    frozen_bytes = frozen.read_bytes()
    snapshot = results.evaluate_batch(target)
    saved = (target / "results.json").read_bytes()
    unrelated = registry.data_dir_for(target).parent / "unregistered/maps/keep.txt"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep")
    stats = registry.prune_data(["demo"], runs_root=target.parent)
    assert stats["pruned"] == 1 and stats["freed_bytes"] > 0
    assert not run.exists()
    assert unrelated.read_text() == "keep"
    assert (target / "results.json").read_bytes() == saved
    assert json.loads(saved)["selection"] == snapshot["selection"]
    assert frozen.read_bytes() == frozen_bytes
    assert (target / "experiment.json").exists()
    assert (target / "report.html").exists()
    assert batch.scan_batch(target)["pruned"]
    with pytest.raises(ValueError, match="incomplete"):
        results.evaluate_batch(target)


@pytest.mark.parametrize("owner", ["local", "remote"])
def test_prune_refuses_owned_batch_and_keeps_artifacts(tmp_path, owner):
    directory, meta = make_batch(tmp_path, 1)
    _, run = make_attempt(directory, meta, 0)
    data = registry.data_dir_for(directory)
    if owner == "local":
        with batch.batch_lock(data, confirm_stopped=False):
            with pytest.raises(ValueError, match="already running"):
                registry.prune_data(["demo"], runs_root=directory.parent)
    else:
        batch.atomic_write_json(data / "active.json", {"host": socket.gethostname() + "-remote"})
        with pytest.raises(ValueError, match="remote owner"):
            registry.prune_data(["demo"], runs_root=directory.parent)
    assert (run / "events.json").exists()
    assert not (directory / "pruned.json").exists()


@pytest.mark.parametrize("ids", [["../outside"], ["demo", "missing"]])
def test_prune_validates_all_targets_before_removal(tmp_path, ids):
    directory, meta = make_batch(tmp_path, 1)
    _, run = make_attempt(directory, meta, 0)
    with pytest.raises(ValueError):
        registry.prune_data(ids, runs_root=directory.parent)
    assert (run / "events.json").exists()


@pytest.mark.parametrize("evidence", ["status", "results"])
def test_status_preserves_missing_selection_and_resume_requires_restore(tmp_path, monkeypatch, evidence):
    from pathlib import Path
    import yaml
    from pbench.cli.run_suite import parse_args

    directory, meta = make_batch(tmp_path, 2)
    attempt, _ = make_attempt(directory, meta, 0)
    if evidence == "results":
        make_attempt(directory, meta, 1)
        results.evaluate_batch(directory)
    original = batch.scan_batch(directory)["selection"]["map_0.yaml"]
    archive = tmp_path / "detached-attempt"
    attempt.rename(archive)
    if evidence == "results":
        (directory / "status.json").unlink()
    # A later attempt must not silently replace the lost selected run.
    make_attempt(directory, meta, 0, 2)
    for _ in range(2):
        state = batch.scan_batch(directory)
        assert not state["complete"]
        assert state["maps"][0]["reason"] == "selected_raw_data_missing"
        assert state["selection"]["map_0.yaml"] == original
    assert not (directory / "selection.json").exists()
    assert not (directory.parent / "index.jsonl").exists()
    template = meta["config"]
    monkeypatch.setattr(batch, "verify_resume", lambda *a, **kw:
                        (template, [Path(item["map_path"]) for item in meta["maps"]]))
    monkeypatch.setattr("pbench.experiments.scheduler.preflight",
                        lambda *a, **kw: pytest.fail("missing data must block before preflight"))
    args = parse_args(["demo", "--results-root", str(directory.parent)], resume=True)
    with pytest.raises(ValueError, match="selected raw data missing"):
        batch.run_batch(args, resume=True, supplied=[])
    with pytest.raises(ValueError, match="incomplete"):
        results.evaluate_batch(directory)
    archive.rename(attempt)
    restored = batch.scan_batch(directory)
    assert restored["maps"][0]["state"] == "valid"
    assert restored["selection"]["map_0.yaml"] == original


@pytest.mark.parametrize("option", [["manual-id"], ["--output-dir", "manual-id"]])
def test_creation_rejects_id_overrides(tmp_path, monkeypatch, option):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        main([*CREATE, *option, "--dry-run"])
    assert stopped.value.code == 2
    assert not (tmp_path / "results").exists()


def test_same_name_creates_independent_batches_under_custom_root(tmp_path, capsys):
    root = tmp_path / "custom-records"
    ids = []
    for _ in range(2):
        with pytest.raises(SystemExit) as stopped:
            main([*CREATE, "--name", "重复实验", "--appoint-map-number", "1", "--dry-run", "--results-root", str(root)])
        assert stopped.value.code == 0
        ids.append(json.loads(capsys.readouterr().out)["batch_id"])
    assert ids[0] != ids[1]
    for batch_id in ids:
        meta = registry.read_meta(root / batch_id)
        assert meta["id"] == batch_id and meta["name"] == "重复实验"
        assert registry.data_dir_for(root / batch_id).name == batch_id
    cli.main(["list", "--name", "重复实验", "--json", "--results-root", str(root)])
    assert {row["id"] for row in json.loads(capsys.readouterr().out)} == set(ids)
