from pathlib import Path
"""Cross-artifact integrity and stable evaluation, without games or model calls."""
import json

import pytest
import yaml

from pbench.experiments.run_config import load_experiment_config
from pbench.experiments.provenance import public_settings, scientific_settings
from pbench.experiments import batch, results
from tests.support.batch import make_batch, make_attempt


@pytest.mark.parametrize("field", ["budget", "model", "protocol", "memory"])
def test_manifest_records_actual_conditions_without_hash_gate(tmp_path, field):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    path = attempt / "attempt.json"
    from pbench.experiments.provenance import scientific_settings, save_manifest
    from pbench.experiments.run_config import config_from_settings
    config = scientific_settings(load_experiment_config(path))
    if field == "budget":
        config["run"]["time_limit_seconds"] = 600
    elif field == "model":
        config["agent"]["settings"]["model"]["reasoning_effort"] = "low"
    elif field == "protocol":
        config["run"]["max_actions_per_decision"] = 2
    else:
        config["agent"]["settings"]["memory_budget"]["max_chars"] = 100
    effective = config_from_settings(config, runtime_config=directory / "invocations/fixture-1.json",
        map_yaml=Path(meta["maps"][0]["map_path"]), output_dir=attempt)
    save_manifest(attempt / "manifest.json", effective, supervised=False)
    manifest = batch.read_json(attempt / "manifest.json")
    assert "scientific_config_sha256" not in manifest
    assert scientific_settings(effective) != meta["config"]


@pytest.mark.parametrize("artifact", ["record.json", "manifest.json", "events.json", "decisions.jsonl"])
def test_same_map_files_from_another_run_are_rejected(tmp_path, artifact):
    directory, meta = make_batch(tmp_path, 1)
    first, _ = make_attempt(directory, meta, 0, 1)
    other, _ = make_attempt(directory, meta, 0, 2)
    (first / artifact).write_bytes((other / artifact).read_bytes())
    assert batch.attempt_verdict(first, meta, meta["maps"][0]) == (None, "invocation_identity_mismatch" if artifact == "manifest.json" else "run_identity_mismatch")


@pytest.mark.parametrize("foreign_id", [None, "another-run"])
def test_foreign_or_unidentified_middle_log_line_is_rejected(tmp_path, foreign_id):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    path = attempt / "decisions.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(1, json.dumps({"type": "diagnostic", "run_id": foreign_id}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert batch.attempt_verdict(attempt, meta, meta["maps"][0]) == (None, "run_identity_mismatch")


def test_evaluation_ignores_legacy_snapshot_and_uses_repository(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    path = attempt / "events.json"
    events = batch.read_json(path)
    events["map_spec"] = {"map_id": "map_0", "progress": [{"id": "legacy"}, {"id": "extra"}]}
    batch.atomic_write_json(path, events)
    assert batch.attempt_verdict(attempt, meta, meta["maps"][0]) == (attempt, "time_limit")
    row = results.evaluate_batch(directory)["runs"][0]
    assert row["progress_total"] == 1
    assert row["map_spec_source"] == "repository"


def test_machine_paths_and_identity_do_not_change_scientific_hash(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    config = public_settings(load_experiment_config(attempt / "attempt.json"))
    config["runtime_config"] = "/other-machine/runtime.yaml"
    config["environment"]["map_yaml"] = "/other-machine/map.yaml"
    config["run"].update(output_dir="/other-machine/output", output_layout="unique", run_id="new-id")
    config["agent"]["settings"]["model"]["api_key"] = "different-credential"
    assert scientific_settings(config) == meta["config"]


def test_actual_runner_artifacts_pass_batch_integrity_validation(tmp_path):
    from pbench.experiments.runner import run_experiment
    from pbench.experiments.provenance import source_identity
    from pbench.env.benchmark.record import BenchmarkRecord
    from pbench.maps.core.map_spec import load_map_spec
    from pbench.profile import profile_identity
    from tests.baselines.test_vlm_baseline import (
        FakeAgentEnv, FakeBaselineAgent, FakeBaselineEnv,
    )
    from tests.support.experiment import Controller
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    config = load_experiment_config(attempt / "attempt.json")
    for name in ("events.json", "manifest.json", "decisions.jsonl"):
        (attempt / name).unlink()
    class Environment(FakeAgentEnv):
        def __init__(self, runtime, config, executor):
            super().__init__(runtime, config, executor)
            self.record = BenchmarkRecord(map_id="map_0", map_spec=load_map_spec("map_0", config.map_yaml))
    class Agent(FakeBaselineAgent):
        def __call__(self, observation):
            from pbench.harnesses.common.trace import emit_model_trace
            emit_model_trace({"type": "model_response", "api_seconds": 0,
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
            return super().__call__(observation)
    meta.update(source=source_identity(), benchmark_profile=profile_identity())
    summary = run_experiment(FakeBaselineEnv(Controller([])), config,
                             agent=Agent(), agent_env_factory=Environment)
    assert summary["completed"]
    assert batch.attempt_verdict(attempt, meta, meta["maps"][0]) == (attempt, "completed")


def test_resume_rejects_changed_budget_before_preflight(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, 1)
    monkeypatch.setattr(batch, "source_identity", lambda: meta["source"])
    monkeypatch.setattr(batch, "profile_identity", lambda: meta["benchmark_profile"])
    meta["max_model_calls"] += 1
    with pytest.raises(ValueError, match="conditions or budgets changed"):
        batch.verify_resume(directory, meta)


def test_batch_snapshot_cannot_preassign_attempt_identity():
    from pbench.experiments.batch_config import load_batch_snapshot
    with pytest.raises(ValueError, match="driver-owned"):
        load_batch_snapshot("run: {run_id: reused-identity}\n")


def test_evaluation_uses_one_verified_cohort(tmp_path, monkeypatch):
    directory, meta = make_batch(tmp_path, 1)
    first, _ = make_attempt(directory, meta, 0)
    make_attempt(directory, meta, 0, 2)
    scan = batch.inspect_batch
    calls = []
    def once(*args, **kwargs):
        calls.append(1)
        assert len(calls) == 1, "evaluation must not select a second cohort"
        return scan(*args, **kwargs)
    monkeypatch.setattr(batch, "inspect_batch", once)
    payload = results.evaluate_batch(directory)
    selected = payload["selection"]["map_0.yaml"]
    assert selected["attempt"] == first.name
    assert payload["runs"][0]["run_id"] == selected["run_id"]


def test_evaluation_reuses_parsed_input_without_rehashing_at_publication(tmp_path, monkeypatch):
    import pbench.eval.evaluate_multiple as evaluator
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    evaluate = evaluator.evaluate_multiple_runs
    def change_after_read(*args, **kwargs):
        result = evaluate(*args, **kwargs)
        with (attempt / "events.json").open("a", encoding="utf-8") as stream:
            stream.write("\n")
        return result
    monkeypatch.setattr(evaluator, "evaluate_multiple_runs", change_after_read)
    payload = results.evaluate_batch(directory)
    assert payload["complete"]
    assert "artifacts" not in payload["selection"]["map_0.yaml"]


def test_batch_reuses_parsed_inputs_through_aggregation_and_reports(tmp_path, monkeypatch):
    from collections import Counter
    from pathlib import Path
    import pbench.eval.evaluate_multiple as evaluator
    import pbench.eval.report as report
    import pbench.experiments.inspection as inspector

    directory, meta = make_batch(tmp_path, 2)
    attempts = [make_attempt(directory, meta, i)[0] for i in range(2)]
    expected = evaluator.evaluate_multiple_runs(attempts, expected_map_runs=2)
    targets = {path / name for path in attempts
               for name in ("events.json", "manifest.json", "record.json")}
    reads, logs = Counter(), Counter()
    open_file, load_log = Path.open, inspector.load_run_log

    def count_reads(path, *args, **kwargs):
        if path in targets and (args[0] if args else kwargs.get("mode", "r")) == "r":
            reads[path] += 1
        return open_file(path, *args, **kwargs)

    def count_logs(path):
        logs[path] += 1
        return load_log(path)

    def reread(*args, **kwargs):
        pytest.fail("validated inputs must be reused, including in HTML reports")

    monkeypatch.setattr(Path, "open", count_reads)
    monkeypatch.setattr(inspector, "load_run_log", count_logs)
    monkeypatch.setattr(evaluator, "evaluate_run", reread)
    monkeypatch.setattr(evaluator, "load_run_log", reread)
    monkeypatch.setattr(report, "load_run_log", reread)
    payload = results.evaluate_batch(directory)
    assert {key: value for key, value in payload["summary"].items() if key != 'costs'} == expected["summary"]
    assert payload['summary']['costs']['benchmark']['attempts'] == 2
    assert reads == {path: 1 for path in targets}
    assert logs == {path: 1 for path in attempts}
    assert len(list((directory / "reports").glob("*.html"))) == 2
