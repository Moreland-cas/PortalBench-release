import copy
import json
from types import SimpleNamespace

import pytest

from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
from pbench.io import atomic_write_json
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.eval.session_loader import build_eval_context, build_eval_context_from_memory


def test_saved_map_resolves_current_repository_yaml(tmp_path, write_yaml, map_spec_raw, monkeypatch):
    from pbench.maps.core import map_spec as maps
    source = write_yaml(map_spec_raw)
    monkeypatch.setattr(maps, "map_id_to_spec_path", lambda _: source)
    record = BenchmarkRecord(map_id=map_spec_raw["map_id"], map_spec_path=source)
    lifecycle = BenchmarkLifecycle(record)
    original = copy.deepcopy(lifecycle.request_map_spec(None))
    record.apply_event({"event_type": "progress", "progress_id": "solved", "life_time": 4})
    path = tmp_path / "run" / "events.json"
    record.save_json(path)
    assert not (path.parent / "map.yaml").exists()
    assert "map_spec_path" not in json.loads(path.read_text(encoding="utf-8"))["run"]
    record.save_json(path)
    assert not (path.parent / "map.yaml").exists()
    assert "map_spec" not in record.to_dict()
    edited = copy.deepcopy(map_spec_raw)
    edited["progress"] = edited["progress"][:1]
    write_yaml(edited)
    context = build_eval_context(session_path=path)
    assert len(context.map_spec["progress"]) == 1
    assert context.map_spec != original
    assert context.map_spec_source == "repository"
    source.unlink()
    with pytest.raises(FileNotFoundError):
        build_eval_context(session_path=path)
    assert build_eval_context_from_memory(session_payload=record.to_dict(), map_spec=original).map_spec == original


def test_respawn_uses_frozen_map(tmp_path, write_yaml, map_spec_raw, fake_console, monkeypatch):
    source = write_yaml(map_spec_raw)
    record = BenchmarkRecord(map_id=map_spec_raw["map_id"], map_spec_path=source)
    lifecycle = BenchmarkLifecycle(record)
    fake_console.poll_events = lambda: []
    monkeypatch.setattr(lifecycle, "wait_for_event_type", lambda *args, **kwargs: {
        "player_view_ready": True, "tick_loop_started": True, "tick_count": 1,
    })
    lifecycle.init_pbench(fake_console, time_limit_seconds=60)
    original = copy.deepcopy(record.map_spec)
    source.unlink()
    record.apply_event({"event_type": "player_death", "life_time": 2})
    lifecycle.init_pbench(fake_console, time_limit_seconds=60)
    assert record.map_spec == original


def test_snapshot_cannot_be_mutated_through_constructor_or_serialization(normalized_map_spec):
    record = BenchmarkRecord(map_id=normalized_map_spec["map_id"], map_spec=normalized_map_spec)
    expected = copy.deepcopy(record.map_spec)
    normalized_map_spec["progress"].clear()
    assert "map_spec" not in record.to_dict()
    assert record.map_spec == expected


def test_legacy_snapshot_and_path_are_ignored(normalized_map_spec):
    record = BenchmarkRecord(map_id=normalized_map_spec["map_id"], map_spec=normalized_map_spec)
    payload = record.to_dict()
    payload["map_spec"] = {"map_id": "another-map"}
    payload["run"]["map_spec_path"] = "missing-legacy.yaml"
    assert build_eval_context_from_memory(session_payload=payload).map_spec == normalized_map_spec


def test_offline_evaluation_rejects_schema3(normalized_map_spec):
    payload = BenchmarkRecord(map_id=normalized_map_spec["map_id"], map_spec=normalized_map_spec).to_dict()
    payload["schema_version"] = 3
    payload["map_spec_sha256"] = "legacy"
    with pytest.raises(ValueError, match="schema version must be 4"):
        build_eval_context_from_memory(session_payload=payload)


@pytest.mark.parametrize("digest", [None, "stale-audit-hash"])
def test_schema4_evaluates_repository_without_checksum_validation(normalized_map_spec, digest):
    payload = BenchmarkRecord(map_id=normalized_map_spec["map_id"], map_spec=normalized_map_spec).to_dict()
    payload["map_content_sha256"] = digest
    if digest is None:
        payload.pop("map_content_sha256")
    assert build_eval_context_from_memory(session_payload=payload).map_spec == normalized_map_spec


def test_session_loader_requires_schema_four(normalized_map_spec):
    record = BenchmarkRecord(
        map_id=normalized_map_spec["map_id"], map_spec=normalized_map_spec
    )
    payload = record.to_dict()
    payload.pop("schema_version")
    with pytest.raises(ValueError, match="schema version must be 4"):
        build_eval_context_from_memory(session_payload=payload)
    payload["schema_version"] = 2
    with pytest.raises(ValueError, match="schema version must be 4"):
        build_eval_context_from_memory(session_payload=payload)


@pytest.mark.parametrize("failure", ["serialization", "replace", "fsync"])
def test_atomic_save_preserves_previous_session_on_failure(tmp_path, monkeypatch, failure):
    path = tmp_path / "events.json"
    atomic_write_json(path, {"previous": True})
    if failure in {"replace", "fsync"}:
        def fail_replace(*args):
            raise OSError("simulated replace failure")
        monkeypatch.setattr(f"pbench.io.persistence.os.{failure}", fail_replace)
        value = {"next": True}
    else:
        value = {"unserializable": object()}
    with pytest.raises((OSError, TypeError)):
        atomic_write_json(path, value)
    assert json.loads(path.read_text(encoding="utf-8")) == {"previous": True}
    assert list(tmp_path.iterdir()) == [path]


def test_manifest_captures_resolved_settings_without_credentials(tmp_path, monkeypatch):
    from pbench.harnesses.base import HarnessConfig as AgentConfig
    from pbench.experiments.run_config import ExperimentConfig, EnvironmentConfig, RunLoopConfig
    from pbench.experiments.provenance import save_manifest
    runtime = tmp_path / "runtime.yaml"
    runtime.write_text("port: 3000\npassword: hidden-runtime\n", encoding="utf-8")
    config = ExperimentConfig(
        runtime_config=runtime,
        environment=EnvironmentConfig(map_yaml=tmp_path / "map.yaml"),
        agent=AgentConfig(method="pbench_baseline_harness", goal="Complete the chamber", settings={"model": {
            "name": "test-model", "api_key": "hidden-agent", "temperature": 0.2,
        }}),
        run=RunLoopConfig(time_limit_seconds=25),
    )
    monkeypatch.setattr("pbench.experiments.provenance.source_identity", lambda: {"commit": "abc"})
    output = tmp_path / "manifest.json"
    save_manifest(output, config, supervised=True)
    text = output.read_text(encoding="utf-8")
    manifest = json.loads(text)
    assert "hidden-" not in text
    from pbench.experiments.provenance import manifest_experiment
    assert manifest_experiment(manifest, output.parent)["agent"]["settings"]["model"]["temperature"] == 0.2
    assert manifest["runtime"]["port"] == 3000
    assert all("hidden-" not in p.read_text(encoding="utf-8") for p in (tmp_path / "config").glob("*.json"))
    assert manifest["source"]["commit"] == "abc"


def test_environment_retains_bootstrap_events_for_final_save(tmp_path, write_yaml, map_spec_raw):
    from pbench.env.benchmark.environment import PortalBenchEnv
    from pbench.env.benchmark.config import PortalBenchEnvConfig
    class Lifecycle:
        def __init__(self, record):
            self.record = record
        def prepare_initial_session(self, *args, **kwargs):
            self.record.apply_event({"event_type": "seen", "seen_entity": "cube", "life_time": 0})
    console = SimpleNamespace(poll_events=lambda: [], poll_raw_text=lambda: "",
                              command=lambda *_args: "")
    runtime = SimpleNamespace(console=console, setpause=lambda: None)
    environment = PortalBenchEnv(runtime, PortalBenchEnvConfig(map_yaml=write_yaml(map_spec_raw)),
                                 None, lifecycle_factory=Lifecycle)
    record = environment.prepare(python_time_limit_seconds=60)
    path = tmp_path / "events.json"
    record.save_json(path)
    assert json.loads(path.read_text(encoding="utf-8"))["lives"] == record.to_dict()["lives"]
    assert record.current_life.events[0]["seen_entity"] == "cube"
    assert list(tmp_path.glob("*.jsonl")) == []
