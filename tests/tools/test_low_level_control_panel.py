from dataclasses import asdict
import json
import random
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from pbench.tools.low_level_control import server as panel
from pbench.control import InputSequenceResult


def test_random_sequences_are_valid_and_hold_across_first_boundary():
    for seed in range(40):
        action = panel.generate_action(6, True, rng=random.Random(seed))
        sequence = panel.parse_action(action)
        assert len(sequence.segments) == 6
        assert sequence.segments[0].keys == sequence.segments[1].keys == ("w",)
        assert sequence.segments[1].mouse_delta != (0, 0)
        assert sequence.segments[-2].buttons
        assert not sequence.segments[-1].keys
        assert sequence.requested_seconds <= 3
    action = panel.generate_action(6, False)
    assert all(not s.buttons for s in panel.parse_action(action).segments)


def test_invalid_json_does_not_connect(tmp_path):
    def fail(**kwargs):
        pytest.fail("Invalid input must not connect to Portal")

    state = panel.PanelState(output_dir=tmp_path, console_factory=fail)
    with pytest.raises(ValueError):
        state.execute({"name": "execute_input_sequence", "arguments": {"segments": [{"seconds": -1}]}})
    assert state.snapshot()["status"] == "idle"


def test_connection_error_is_returned_and_saved(tmp_path):
    def fail(**kwargs):
        raise ConnectionRefusedError("offline")

    state = panel.PanelState(output_dir=tmp_path, console_factory=fail)
    state.execute(panel.generate_action())
    state.worker.join(timeout=3)
    snapshot = state.snapshot()
    assert snapshot["status"] == "error"
    assert "-netconport 2000" in snapshot["error"]
    saved = json.loads((tmp_path / snapshot["run_id"] / "result.json").read_text(encoding="utf-8"))
    assert saved["action"] == snapshot["action"]


def test_stop_concurrent_execution_and_cleanup(monkeypatch, tmp_path):
    started = threading.Event()
    finish = threading.Event()
    calls = []

    class Console:
        def __init__(self, **kwargs):
            pass

        def command(self, command, **kwargs):
            calls.append(command)

        def poll_events(self):
            return []

        def close(self):
            calls.append("close")

    class Window:
        def __init__(self, **kwargs):
            self.input = self

        def activate_window(self):
            calls.append("focus")

        def release_all(self):
            calls.append("release")

        def get_window_rect(self):
            raise RuntimeError("no test image")

    class Low:
        def __init__(self, input):
            pass

        def execute(self, sequence, *, should_abort, **kwargs):
            started.set()
            assert finish.wait(3)
            reason = should_abort()
            assert reason == "stopped by user"
            return InputSequenceResult(False, reason, 0, sequence.requested_seconds, 0.1, True)

    monkeypatch.setattr(panel, "foreground_window", lambda: None)
    monkeypatch.setattr(panel, "restore_foreground", lambda handle: None)
    monkeypatch.setattr(panel, "TimedInputExecutor", Low)
    state = panel.PanelState(output_dir=tmp_path, console_factory=Console, window_factory=Window)
    state.execute(panel.generate_action())
    try:
        assert started.wait(3)
        with pytest.raises(RuntimeError, match="already running"):
            state.execute(panel.generate_action())
        state.stop()
    finally:
        finish.set()
        state.close()
    assert state.snapshot()["status"] == "aborted"
    assert calls == ["gameui_hide; setpause", "focus", "release", "unpause", "release", "setpause", "close"]
    assert "Screenshot unavailable" in state.snapshot()["warnings"][0]


def test_http_generate_validation_and_origin(tmp_path):
    state = panel.PanelState(output_dir=tmp_path)
    server = panel.ThreadingHTTPServer(("127.0.0.1", 0), panel.make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def post(path, value, origin=None):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        request = Request(base + path, data=json.dumps(value).encode(), headers=headers)
        with urlopen(request, timeout=3) as response:
            return json.load(response)

    try:
        with urlopen(base, timeout=3) as response:
            assert "Input sequence JSON" in response.read().decode()
        action = post("/api/generate", {"count": 4})
        assert len(panel.parse_action(action).segments) == 4
        with pytest.raises(HTTPError) as invalid:
            post("/api/execute", {"name": "turn", "arguments": {}})
        assert invalid.value.code == 400
        with pytest.raises(HTTPError) as cross_origin:
            post("/api/execute", action, origin="http://other.invalid")
        assert cross_origin.value.code == 403
        assert state.snapshot()["status"] == "idle"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
