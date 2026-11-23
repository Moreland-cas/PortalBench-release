"""Batch lifecycle tests with real persisted artifacts, without game/API access."""
import json
from pathlib import Path

import pytest
import yaml

from pbench.cli.run_suite import parse_args
from pbench.experiments import batch
from pbench.experiments.composition import compose, select_maps
from pbench.experiments.batch_config import DEFAULT_RUNTIME_CONFIG, render_batch_config, dump_config
from pbench.experiments.registry import data_dir_for


from tests.support.batch import make_batch, make_attempt


def test_exhausted_provider_refusal_is_visible_but_excluded_from_default_resume(tmp_path):
    directory, meta = make_batch(tmp_path, 3)
    refused, _ = make_attempt(directory, meta, 0, stop='agent_error')
    records = [json.loads(x) for x in (refused / 'decisions.jsonl').read_text().splitlines()]
    records[-1]['error'] = {'phase': 'infer_action', 'type': 'ProviderRefusalError',
                            'message': 'Provider refusal: decision_retry_limit'}
    (refused / 'decisions.jsonl').write_text(
        ''.join(json.dumps(x) + '\n' for x in records), encoding='utf-8')
    make_attempt(directory, meta, 1, stop='agent_error')
    state = batch.scan_batch(directory)
    assert state['maps'][0]['attempts'][-1]['resume_blocked']
    assert state['counts']['error'] == 2
    assert set(batch.sample_unfinished_maps(meta, state, None, 1)) == {'map_1.yaml', 'map_2.yaml'}
    chosen = tmp_path / 'selected.yaml'
    chosen.write_text('- map_0.yaml\n- map_1.yaml\n', encoding='utf-8')
    assert batch.sample_unfinished_maps(meta, state, None, 1, chosen) == ['map_1.yaml']
    assert batch.sample_unfinished_maps(meta, state, None, 1, chosen,
                                        retry_provider_refusals=True) == ['map_0.yaml', 'map_1.yaml']
    assert parse_args(['demo', '--retry-provider-refusals'], resume=True).retry_provider_refusals
    # A later successful explicit attempt restores ordinary valid-map selection.
    make_attempt(directory, meta, 0, number=2)
    state = batch.scan_batch(directory)
    assert state['maps'][0]['state'] == 'valid'
    assert 'map_0.yaml' not in batch.sample_unfinished_maps(meta, state, None, 1)


def test_attempts_are_selected_directly_in_frozen_map_order(tmp_path):
    from pbench.experiments.results import selected_run_dirs
    directory, meta = make_batch(tmp_path)
    first, direct = make_attempt(directory, meta, 0)
    second, _ = make_attempt(directory, meta, 1)
    assert direct == first
    assert batch.scan_batch(directory)["complete"]
    assert selected_run_dirs(directory) == [first.resolve(), second.resolve()]


def test_first_valid_attempt_selected_and_incomplete_merge_rejected(tmp_path):
    from pbench.experiments.results import selected_run_dirs, evaluate_batch
    directory, meta = make_batch(tmp_path)
    make_attempt(directory, meta, 0, 1, stop="human_stop")
    _, chosen = make_attempt(directory, meta, 0, 2)
    make_attempt(directory, meta, 0, 3, stop="completed")
    state = batch.scan_batch(directory)
    assert state["counts"] == {"pending": 1, "running": 0, "valid": 1, "interrupted": 0, "error": 0}
    assert state["selection"]["map_0.yaml"]["attempt"] == "attempt-002"
    with pytest.raises(ValueError, match="incomplete"):
        evaluate_batch(directory)
    assert not (directory / "results.json").exists()
    _, second = make_attempt(directory, meta, 1)
    assert selected_run_dirs(directory) == [chosen.resolve(), second.resolve()]


@pytest.mark.parametrize("damage", ["events", "trace", "config", "source", "profile", "model"])
def test_attempt_checks_structure_and_identity_but_accepts_provenance_drift(tmp_path, damage):
    directory, meta = make_batch(tmp_path, 1)
    attempt, run = make_attempt(directory, meta, 0)
    if damage == "events":
        (run / "events.json").write_text('{"broken":', encoding="utf-8")
    elif damage == "trace":
        with (run / "decisions.jsonl").open("a") as stream:
            stream.write("torn line\n")
    elif damage == "config":
        (attempt / "attempt.json").write_text("changed: true", encoding="utf-8")
    else:
        provenance = batch.read_json(run / "manifest.json")
        if damage == "model":
            provenance["scientific_config_sha256"] = "changed"
        else:
            provenance["source" if damage == "source" else "benchmark_profile"] = {"changed": True}
        batch.atomic_write_json(run / "manifest.json", provenance)
    state = batch.scan_batch(directory)
    if damage in {"source", "profile", "model"}:
        assert state["complete"] and state["counts"]["valid"] == 1
    else:
        assert not state["complete"]
        assert state["counts"]["error"] == 1


def test_composition_owns_memory_and_has_no_implicit_model_defaults(tmp_path):
    from pbench.experiments.run_config import load_experiment_config
    template, budget, sources = compose("main", "pbench_baseline_harness", "openai_6_1_sol_xhigh")
    assert budget == {"game_time_seconds": 300, "max_interactions": 300}
    assert template["agent"]["settings"]["memory_budget"]["max_chars"] == 4096
    assert "inherit_defaults" not in template["agent"]
    assert set(sources) == {"track", "harness", "model"}
    map_path = next(batch.SPECS_DIR.glob("*.yaml"))
    rendered = render_batch_config(template, runtime_config=DEFAULT_RUNTIME_CONFIG,
        map_yaml=map_path, time_limit=300, max_model_calls=300, output_dir=tmp_path)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(dump_config(rendered), encoding="utf-8")
    config = load_experiment_config(config_path)
    assert config.agent.settings["model"].get("proxy_url") is None
    assert config.agent.settings["model"]["reasoning_effort"] == "xhigh"


def test_track_cannot_own_memory(tmp_path):
    track = tmp_path / "bad.yaml"
    track.write_text("agent_input:\n  memory: {enabled: true}\nbudget: {game_time_seconds: 300, max_model_calls: 300}")
    with pytest.raises(ValueError, match="memory belongs"):
        compose(str(track), "pbench_baseline_harness", "random")


def test_single_run_example_uses_composed_sources():
    from pbench.experiments.run_config import load_experiment_config
    from pbench.experiments.batch_config import CONFIGS_DIR
    config = load_experiment_config(CONFIGS_DIR / "examples/native_test.yaml")
    assert config.run.time_limit_seconds == 300
    assert config.run.max_interactions == 300
    assert config.agent.settings["model"]["name"] == "openai/gpt-6.1-sol"
    assert config.agent.settings["memory_budget"]["max_chars"] == 4096


def test_random_selection_and_explicit_list(tmp_path):
    for i in range(10):
        (tmp_path / f"map_{i}.yaml").write_text(f"map_id: {i}")
    first, selection = select_maps(tmp_path, n=4, seed=42)
    assert len(set(first)) == 4
    assert first == select_maps(tmp_path, n=4, seed=42)[0]
    listing = tmp_path / "list.txt"
    listing.write_text(yaml.safe_dump([p.name for p in first]), encoding="utf-8")
    assert select_maps(tmp_path, n=0, seed=None, map_list=listing)[0] == first
    listing.write_text("- map_0.yaml\n- map_0.yaml\n")
    with pytest.raises(ValueError, match="duplicate"):
        select_maps(tmp_path, n=4, seed=None, map_list=listing)


def test_batch_lock_rejects_live_owner_and_requires_remote_confirmation(tmp_path):
    with batch.batch_lock(tmp_path, confirm_stopped=False):
        with pytest.raises(ValueError, match="already running"):
            with batch.batch_lock(tmp_path, confirm_stopped=False):
                pass
    assert not (tmp_path / "active.json").exists()
    batch.atomic_write_json(tmp_path / "active.json", {"host": "remote", "pid": 1})
    with pytest.raises(ValueError, match="remote owner"):
        with batch.batch_lock(tmp_path, confirm_stopped=False):
            pass
    with batch.batch_lock(tmp_path, confirm_stopped=True):
        assert (tmp_path / "active.json").exists()


def test_resume_checks_map_presence_without_hashing_sources_or_maps(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, 1)
    path = tmp_path / "map_0.yaml"
    def unexpected_hash(*args):
        pytest.fail("resume must not compute source, profile or map hashes")
    for name in ("source_identity", "profile_identity"):
        monkeypatch.setattr(batch, name, unexpected_hash)
    assert batch.verify_resume(directory, meta)[1] == [path]
    path.write_text("changed: true")
    assert batch.verify_resume(directory, meta)[1] == [path]
    monkeypatch.setattr(batch, "SPECS_DIR", tmp_path / "missing-specs")
    path.unlink()
    with pytest.raises(FileNotFoundError):
        batch.verify_resume(directory, meta)


def test_resume_dispatches_only_missing_maps_with_new_gpu_resources(tmp_path, monkeypatch):
    import pbench.experiments.scheduler as scheduler
    import pbench.experiments.results as results
    directory, meta = make_batch(tmp_path)
    make_attempt(directory, meta, 0)
    template = meta["config"]
    actual_maps = list(batch.SPECS_DIR.glob("*.yaml"))[:2]
    monkeypatch.setattr(batch, "verify_resume", lambda *a, **kw: (template, actual_maps))
    monkeypatch.setattr(scheduler, "preflight", lambda *a, **kw: [])
    calls = []
    def run(configs, names, **kwargs):
        calls.append((names, kwargs))
        return [], False, False
    monkeypatch.setattr(scheduler, "run_dynamic_suite", run)
    args = parse_args(["demo", "--results-root", str(directory.parent), "--gpus", "2,5", "--instances_per_gpu", "3"], resume=True)
    assert batch.run_batch(args, resume=True, supplied=["resume", "demo"]) == 1
    assert calls[0][0] == ["map_1.yaml"]
    assert calls[0][1]["gpu_ids"] == [2, 5]
    assert calls[0][1]["workers"] == 6
    assert not (data_dir_for(directory) / "maps/map_0/attempt-002").exists()
    assert (data_dir_for(directory) / "maps/map_1/attempt-001/attempt.json").exists()


def test_compare_requires_fresh_complete_results_and_explicit_intersection(tmp_path):
    from pbench.experiments.comparison import compare_batches
    left, lm = make_batch(tmp_path / "left", 2)
    right, rm = make_batch(tmp_path / "right", 1)
    for directory, meta in ((left, lm), (right, rm)):
        for i in range(len(meta["maps"])):
            make_attempt(directory, meta, i)
        state = batch.scan_batch(directory)
        batch.atomic_write_json(directory / "results.json", {"complete": True,
            "selection": state["selection"], "summary": {"progress": {"aggregation": "v1"}},
            "evaluator_source": {"source_sha256": "eval"}, "runs": [
                {"map": Path(item["map"]).stem, "progress_prefix": 0, "progress_total": 1,
                 "completed": False} for item in meta["maps"]]})
    with pytest.raises(ValueError, match="map sets differ"):
        compare_batches(left, right)
    report = compare_batches(left, right, common_maps=True)
    assert report["n_maps"] == 1
    assert report["left"]["progress"] == 0
    # An archive move does not invalidate an otherwise identical selection.
    saved = batch.read_json(right / "results.json")
    saved["selection"]["map_0.yaml"]["run_dir"] = "/old-server/archive/native-test"
    batch.atomic_write_json(right / "results.json", saved)
    assert compare_batches(left, right, common_maps=True)["n_maps"] == 1
    (data_dir_for(right) / "maps/map_0/attempt-001/events.json").write_text("{}")
    with pytest.raises(ValueError, match="incomplete"):
        compare_batches(left, right, common_maps=True)


def test_complete_batch_evaluates_real_events_and_preserves_selection(tmp_path):
    from pbench.experiments.results import evaluate_batch
    directory, meta = make_batch(tmp_path, 2)
    for i in range(2):
        make_attempt(directory, meta, i)
    payload = evaluate_batch(directory)
    assert payload["complete"] is True
    assert payload["n_runs"] == 2
    assert payload["summary"]["progress"]["final_progress"] == 0
    assert set(payload["selection"]) == {"map_0.yaml", "map_1.yaml"}
    assert (directory / "results.json").is_file()
