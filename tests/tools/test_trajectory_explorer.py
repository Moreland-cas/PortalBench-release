import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

from PIL import Image
import pytest

from pbench.tools.trajectory_explorer.index import RunIndex
from pbench.tools.trajectory_explorer.server import ExplorerState, build_parser, make_handler
from pbench.tools.trajectory_explorer.trajectory import image_path, load_trajectory, render_image


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def observation(life, step, time):
    return {"type": "observation", "life_id": life, "env_step": step,
            "game_time_seconds": time, "frame_ref": {"life_id": life, "env_step": step}}


def record(kind, life=0, step=0, **kwargs):
    return {"type": kind, "frame_ref": {"life_id": life, "env_step": step}, **kwargs}


@pytest.fixture
def archive(tmp_path, monkeypatch):
    data = tmp_path / "data"
    batch = data / "run_data" / "batch1"
    attempt = batch / "maps" / "123_456" / "attempt-001"
    attempt.mkdir(parents=True)
    write_json(batch / "batch.json", {"batch_id": "batch1", "records_dir": "../../../results/batch1"})
    meta = {"id": "batch1", "name": "Example", "config": {"agent": {"settings": {"model": {"name": "provider/model", "reasoning_effort": "high"}}}},
            "components": {"track": {"name": "main.yaml"}},
            "execution_revisions": {"imported": {"components": {"track": {"name": "main.yaml"}},
                                                 "config": {"agent": {"settings": {"model": {"name": "provider/model", "reasoning_effort": "low"}}}}}}}
    write_json(tmp_path / "results" / "batch1" / "experiment.json", meta)
    write_json(attempt / "manifest.json", {"run_id": "run1", "invocation_id": "imported"})
    write_json(attempt / "record.json", {"state": "finished", "outcome": {"status": "time_limit"}})
    ref = {"life_id": 0, "env_step": 0}
    memory = {"text": "committed notebook", "images": [{**ref, "note": "door"}]}
    records = [
        {"type": "run_start", "memory_budget": {"enabled": True}, "observation_policy": {"obs_image_size": [852, 480]}},
        observation(0, 0, 0),
        record("model_error", response_complete=False, api_seconds=2, error_category="timeout"),
        record("model_response", response_complete=True, api_seconds=1, raw_text='broken'),
        record("model_error", response_complete=True, api_seconds=0, error_category="invalid_json"),
        record("model_response", response_complete=True, api_seconds=3, raw_text=json.dumps({"reasoning": "look", "memory": {"text": "unvalidated suggestion"}, "actions": [{"name": "wait", "arguments": {"seconds": 1}}]}), usage={"cost": 0.2, "prompt_tokens": 10, "completion_tokens": 5}),
        record("memory_update", memory=memory, report={"errors": ["image repaired"]}),
        record("agent_action", action={"actions": [{"name": "wait", "arguments": {"seconds": 1}}]}),
        record("action_result", env_step=1, result=[{"ok": False, "reason": "blocked"}]),
        observation(0, 1, 5),
        record("model_response", step=1, response_complete=True, raw_text='{"notes":"before death"}'),
        observation(1, 2, 10),
        record("model_response", life=1, step=2, response_complete=True, raw_text='{"notes":"new life"}'),
        observation(1, 3, 12),
        {"type": "run_end", "status": "time_limit", "game_time_seconds": 12},
    ]
    (attempt / "decisions.jsonl").write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    spec = {"map_id": "123/456", "progress": [{"id": "a", "description": "Open door"}, {"id": "b"}, {"id": "c"}]}
    write_json(tmp_path / "repository-map.json", spec)
    monkeypatch.setattr("pbench.eval.session_loader.load_yaml_map_spec", lambda map_id:
                        json.loads((tmp_path / "repository-map.json").read_text(encoding="utf-8")))
    session = {"schema_version": 4, "run": {"run_id": "run1", "map_id": "123/456", "time_limit_seconds": 300},
               "lives": [
                   {"life_id": 0, "time_end": 10, "events": [
                       {"event_type": "progress", "life_time": 2, "progress_id": "a", "completed_model_calls": 2},
                       {"event_type": "death", "life_time": 10, "completed_model_calls": 3}]},
                   {"life_id": 1, "time_end": 2, "events": [
                       {"event_type": "progress", "life_time": 1, "progress_id": "a", "completed_model_calls": 4},
                       {"event_type": "progress", "life_time": 2, "progress_id": "c", "post_terminal": True}]}]}
    write_json(attempt / "events.json", session)
    images = attempt / "rgb_images"
    images.mkdir()
    Image.new("RGB", (852, 480), "#558899").save(images / "life000_step000000.jpg")
    thumbs = data / "pbench_maps" / "123"
    thumbs.mkdir(parents=True)
    Image.new("RGB", (64, 64)).save(thumbs / "thumb1.jpg")
    return data, attempt


def test_default_data_root_is_checkout_relative(monkeypatch, tmp_path):
    from pbench.tools.trajectory_explorer import index
    monkeypatch.setattr(index, "source_checkout", lambda: tmp_path / "checkout")
    monkeypatch.chdir(tmp_path)
    assert build_parser().parse_args([]).data_root == tmp_path / "checkout" / "data"


def test_index_keeps_attempts_and_resolves_imported_track(archive):
    data, attempt = archive
    other = attempt.with_name("attempt-002")
    other.mkdir()
    (other / "decisions.jsonl").write_text('{"type":"run_start"}', encoding="utf-8")
    write_json(other / "manifest.json", {"run_id": "run2"})
    write_json(other / "record.json", {"outcome": {"status": "completed"}})
    index = RunIndex(data)
    index.refresh()
    assert len(index.rows) == 2
    first = next(r for r in index.rows if r["run_id"] == "run1")
    assert first["track"] == "main"
    assert first["effort"] == "low"
    assert first["thumbnail"] == "/api/thumbnail/123"
    assert first["progress_prefix"] is None  # No made-up summary for unselected attempts.
    index.refresh()
    assert len(index.rows) == 2
    write_json(attempt / "record.json", {"outcome": {"status": "agent_error"}})
    index.refresh()
    assert len(index.rows) == 1
    assert first["id"] not in index.paths
    assert index.payload()["excluded_runs"] == 1
    diagnostic = RunIndex(data, include_abnormal=True)
    diagnostic.refresh()
    assert diagnostic.row(first["id"])["status"] == "agent_error"
    assert len(diagnostic.rows) == 2


@pytest.mark.parametrize("status,extra,included", [
    ("completed", {}, True), ("time_limit", {}, True),
    ("interaction_limit", {}, True), ("decision_limit", {}, True),
    ("model_call_limit", {}, True), ("interrupted", {}, False),
    ("environment_error", {}, False), ("running", {}, False),
    ("completed", {"run_end_present": False}, False),
    ("time_limit", {"persistence_error": "write failed"}, False),
])
def test_default_index_excludes_abnormal_endings(archive, status, extra, included):
    data, attempt = archive
    write_json(attempt / "record.json", {"outcome": {"status": status, **extra}})
    index = RunIndex(data)
    index.refresh()
    assert len(index.rows) == int(included)
    assert len(index.paths) == int(included)
    assert index.excluded_runs == int(not included)
    index.refresh()  # Cache must preserve the same filtering policy.
    assert len(index.rows) == int(included)


def test_frame_identity_retries_and_committed_memory(archive):
    _, attempt = archive
    data = load_trajectory(attempt, {"id": "example"})
    first, second = data["frames"][:2]
    assert first["memory_in"] == {"text": "", "images": []}
    assert first["memory_out"]["text"] == "committed notebook"
    assert second["memory_in"] == first["memory_out"]
    assert len(first["responses"]) == 2
    assert len(first["results"]) == 1  # Result's env_step advanced, frame_ref did not.
    assert first["usage"]["api_seconds"] == 6
    assert first["usage"]["cost"] is None  # Failed attempt and missing usage.
    assert first["output"]["reasoning"] == "look"
    assert {"error", "failure", "memory", "milestone"}.issubset(first["flags"])
    assert data["summary"]["model_calls"] == 4
    assert not data["frames"][-1]["has_decision"]


def test_progress_and_events_cross_lives_without_future_credit(archive):
    _, attempt = archive
    data = load_trajectory(attempt, {})
    assert data["summary"]["progress_prefix"] == 1
    assert data["summary"]["progress_total"] == 3
    assert data["frames"][0]["progress"] == {"current": 0, "best": 0}
    assert data["frames"][1]["progress"] == {"current": 1, "best": 1}
    assert data["frames"][2]["progress"] == {"current": 0, "best": 1}
    assert data["frames"][3]["progress"] == {"current": 1, "best": 1}
    assert next(e for e in data["events"] if e["rank"] == 1)["frame"] == 0
    assert next(e for e in data["events"] if e["type"] == "death")["frame"] == 1
    assert data["events"][-1]["time"] == 11  # Offset by the prior life's duration.
    assert all(e["raw"].get("progress_id") != "c" for e in data["events"])


def test_empty_life_resets_current_progress(archive):
    _, attempt = archive
    path = attempt / "events.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lives"][1]["events"] = []
    write_json(path, payload)
    data = load_trajectory(attempt, {})
    assert data["frames"][-1]["progress"] == {"current": 0, "best": 1}


def test_coverage_timeline_is_attributed_and_excludes_future_hits(archive):
    data_root, attempt = archive
    path = attempt / "events.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    source = data_root.parent / "repository-map.json"
    spec = json.loads(source.read_text(encoding="utf-8"))
    spec["seen"] = ["a", "b"]
    spec["triggers"] = [{"targetname": "button", "output": "Pressed"}]
    write_json(source, spec)
    payload["lives"][0]["events"].extend([
        {"event_type": "seen", "seen_entity": "a", "life_time": 1, "completed_model_calls": 2},
        {"event_type": "seen", "seen_entity": "b", "life_time": 6, "completed_model_calls": 3},
        {"event_type": "trigger", "trigger_entity": "button", "trigger_function": "Pressed", "life_time": 3, "completed_model_calls": 2},
    ])
    write_json(path, payload)
    data = load_trajectory(attempt, {})
    assert data["coverage"]["seen"]["rate"] == 1
    assert data["coverage"]["seen"]["points"][1]["frame"] == 0
    assert data["frames"][0]["coverage"]["seen"]["rate"] == 0
    assert data["frames"][1]["coverage"]["seen"]["rate"] == 0.5
    assert data["frames"][1]["coverage"]["trigger"]["rate"] == 1
    assert data["frames"][2]["coverage"]["seen"]["rate"] == 1


def test_partial_logs_and_missing_session_remain_browsable(archive):
    _, attempt = archive
    with (attempt / "decisions.jsonl").open("a", encoding="utf-8") as stream:
        stream.write('\n{"type":')
    (attempt / "events.json").rename(attempt / "missing-events.json")
    data = load_trajectory(attempt, {})
    assert len(data["frames"]) == 4
    assert data["frames"][0]["progress"]["best"] is None
    assert len(data["warnings"]) >= 2


def test_image_reference_cannot_escape_attempt(archive):
    _, attempt = archive
    frame = {"ref": {"life_id": 0, "env_step": 0}, "observation": {"obs_path": "../../secret.jpg"}}
    with pytest.raises(ValueError, match="outside"):
        image_path(attempt, frame)


def test_reconstructed_historical_image_uses_half_resolution(archive):
    import io
    _, attempt = archive
    data = load_trajectory(attempt, {})
    current, _ = render_image(attempt, data, 0, "model")
    historical, _ = render_image(attempt, data, 0, "model", historical=True)
    assert Image.open(io.BytesIO(current)).size == (852, 480)
    assert Image.open(io.BytesIO(historical)).size == (426, 240)


def test_http_readonly_routes_and_assets(archive):
    data, _ = archive
    state = ExplorerState(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(base + "/api/index") as response:
            index = json.load(response)
        key = index["runs"][0]["id"]
        with urlopen(base + f"/api/run/{key}") as response:
            assert len(json.load(response)["frames"]) == 4
        for route in ["/", "/app.js", "/style.css", "/api/thumbnail/123", f"/api/image/{key}/0"]:
            with urlopen(base + route) as response:
                assert response.status == 200
        for route, expected in [(f"/api/image/{key}/-1", 404), ("/../manifest.json", 404), (f"/api/image/{key}/0?mode=unknown", 400)]:
            with pytest.raises(HTTPError) as error:
                urlopen(base + route)
            assert error.value.code == expected
        with pytest.raises(HTTPError) as error:
            urlopen(Request(base + "/api/actions", method="POST"))
        assert error.value.code == 405
        with urlopen(Request(base + "/api/refresh", method="POST")) as response:
            assert len(json.load(response)["runs"]) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
