from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


from pbench.tools.live_tests import server

WEB_DIR = Path(server.__file__).parent


def load_server_module():
    from pbench.tools.live_tests import server
    return server


def test_registry_commands_are_whitelisted_and_use_argument_arrays():
    server = load_server_module()

    command = server.build_command(
        "turn_view",
        {"direction": "right", "degrees": "45"},
        host="127.0.0.1",
        netconport=2000,
        window_title="PORTAL 2 - Direct3D 9",
    )

    assert command[0] == sys.executable
    assert command[1] == "-u"
    assert command[2].endswith("test_turn_view.py")
    assert command[3:5] == ["right", "45"]
    assert command[-6:] == [
        "--host",
        "127.0.0.1",
        "--netconport",
        "2000",
        "--window-title",
        "PORTAL 2 - Direct3D 9",
    ]

    with pytest.raises(ValueError, match="unknown test"):
        server.build_command(
            "../../arbitrary",
            {},
            host="127.0.0.1",
            netconport=2000,
            window_title="Portal",
        )


def test_registry_rejects_invalid_choice_and_omits_blank_optional_identity():
    server = load_server_module()

    with pytest.raises(ValueError, match="direction"):
        server.build_command(
            "turn_view",
            {"direction": "sideways", "degrees": 30},
            host="127.0.0.1",
            netconport=2000,
            window_title="Portal",
        )

    command = server.build_command(
        "pickup_cube",
        {"targetname": "cube-1", "entity_index": ""},
        host="localhost",
        netconport=2000,
        window_title="Portal",
    )
    assert "--targetname" in command
    assert "cube-1" in command
    assert "--entity-index" not in command


def test_level_view_is_registered_without_action_parameters():
    server = load_server_module()

    assert server.TESTS["level_view"]["group"] == "视角与微调"
    command = server.build_command(
        "level_view",
        {},
        host="127.0.0.1",
        netconport=2000,
        window_title="PORTAL 2 - Direct3D 9",
    )

    assert command[2].endswith("test_level_view.py")
    assert command[3:] == [
        "--host",
        "127.0.0.1",
        "--netconport",
        "2000",
        "--window-title",
        "PORTAL 2 - Direct3D 9",
    ]


def test_traverse_portal_by_color_is_registered():
    server = load_server_module()

    command = server.build_command(
        "portal_by_color",
        {"color": "orange"},
        host="127.0.0.1",
        netconport=2000,
        window_title="Portal",
    )

    assert command[2].endswith("test_traverse_portal.py")
    assert command[3] == "orange"


def test_portal_traversable_probe_is_registered():
    server = load_server_module()

    command = server.build_command(
        "portal_traversable",
        {"color": "blue", "timeout": 0.75},
        host="127.0.0.1",
        netconport=2000,
        window_title="Portal",
    )

    assert command[2].endswith("test_is_portal_traversable.py")
    assert command[3:6] == ["blue", "--timeout", "0.75"]


def test_child_output_is_split_into_python_and_console_channels():
    server = load_server_module()
    with server.STATE.lock:
        server.STATE.logs.clear()

    server._log_process_line("ordinary Python output\n")
    server._log_process_line("::PORTAL_CONSOLE::> unpause\n")
    server._log_process_line("\n")

    with server.STATE.lock:
        logs = list(server.STATE.logs)
    assert [(item["source"], item["message"]) for item in logs] == [
        ("PYTHON", "ordinary Python output"),
        ("CONSOLE", "> unpause"),
    ]


def test_web_page_has_separate_python_and_console_terminals():
    page = (WEB_DIR / "static" / "index.html").read_text(encoding="utf-8")

    assert 'id="pythonTerminal"' in page
    assert 'id="consoleTerminal"' in page
    assert 'id="terminal"' not in page


def test_pose_delta_uses_initial_agent_frame_and_shortest_angle(capsys):
    helper_dir = Path(__file__).parents[1] / "manual" / "high_level"
    sys.path.insert(0, str(helper_dir))
    try:
        import _live_game

        before = SimpleNamespace(
            origin=(10.0, 20.0, 30.0),
            eye_angles=(0.0, 179.0, 0.0),
            raw={
                "forward": (0.0, 1.0, 0.0),
                "right": (-1.0, 0.0, 0.0),
                "up": (0.0, 0.0, 1.0),
            },
        )
        after = SimpleNamespace(
            origin=(7.0, 24.0, 42.0),
            eye_angles=(2.0, -179.0, -1.0),
        )
        _live_game.print_pose_delta(before, after)
    finally:
        sys.path.remove(str(helper_dir))

    output = capsys.readouterr().out
    payload = json.loads(output[output.index("{"):])
    delta = payload["delta_in_initial_agent_frame"]
    assert delta == {
        "distance": 13.0,
        "forward": 4.0,
        "pitch_degrees": 2.0,
        "right": 3.0,
        "roll_degrees": -1.0,
        "up": 12.0,
        "yaw_degrees": 2.0,
    }


def test_artifact_marker_exposes_only_registered_existing_image(tmp_path, monkeypatch):
    server = load_server_module()
    image = tmp_path / "projection.png"
    image.write_bytes(b"png")
    monkeypatch.setitem(server.ARTIFACTS, "visible_entity_boxes", image)
    with server.STATE.lock:
        server.STATE.logs.clear()
        server.STATE.artifact = None

    server._log_process_line("::WEB_ARTIFACT::visible_entity_boxes\n")
    with server.STATE.lock:
        artifact = server.STATE.artifact
    assert artifact is not None
    assert artifact["id"] == "visible_entity_boxes"
    assert artifact["url"].startswith(
        "/api/artifact/visible_entity_boxes?v="
    )

    server._log_process_line("::WEB_ARTIFACT::../../secret\n")
    with server.STATE.lock:
        assert server.STATE.artifact == artifact


def test_web_page_shows_artifact_but_omits_program_result_and_history():
    page = (WEB_DIR / "static" / "index.html").read_text(encoding="utf-8")

    assert 'id="artifactPanel"' in page
    assert 'id="artifactImage"' in page
    assert 'id="programResult"' not in page
    assert 'id="history"' not in page


def test_image_point_tests_are_registered_with_visual_picker():
    server = load_server_module()

    for test_id in ("aim_image", "navigate_image"):
        assert server.TESTS[test_id]["image_point_selector"] is True
        command = server.build_command(
            test_id,
            {"u": 0.25, "v": 0.75},
            host="127.0.0.1",
            netconport=2000,
            window_title="PORTAL 2 - Direct3D 9",
        )
        assert command[3:5] == ["0.25", "0.75"]

    assert server.TESTS["aim_image"]["script"].endswith(
        "test_aim_at_image_point.py"
    )
    navigate_command = server.build_command(
        "navigate_image",
        {"u": 0.25, "v": 0.75, "tolerance": 32, "timeout": 6},
        host="127.0.0.1",
        netconport=2000,
        window_title="Portal",
    )
    assert navigate_command[3:9] == [
        "0.25",
        "0.75",
        "--tolerance",
        "32",
        "--timeout",
        "6",
    ]










def test_drop_turret_from_height_takes_no_parameters():
    server = load_server_module()

    command = server.build_command(
        "drop_turret_from_height",
        {},
        host="127.0.0.1",
        netconport=2000,
        window_title="Portal",
    )

    assert command[2].endswith("test_drop_turret_from_height.py")
    assert "--direction" not in command


def test_web_frontend_supports_current_image_selection():
    script = (WEB_DIR / "static" / "app.js").read_text(encoding="utf-8")

    assert "/api/current-game-image" in script
    assert "captureGameImage" in script
    assert "selectImagePoint" in script
    assert "image-point-marker" in script


def test_capture_prepares_hidden_paused_game_before_reading_window(monkeypatch):
    server = load_server_module()
    events = []

    class FakeConsole:
        def __init__(self, **kwargs):
            events.append(("console", kwargs))

        def send(self, command):
            events.append(("send", command))

        def command(self, command, **kwargs):
            events.append(("command", command, kwargs))
            return "PBENCH_WEB_CAPTURE_READY"

        def close(self):
            events.append(("close",))

    class FakeControl:
        def __init__(self, **kwargs):
            events.append(("control", kwargs))

        def capture_window_bgr(self, image_size):
            events.append(("capture", image_size))
            return object()

    class FakeEncoded:
        @staticmethod
        def tobytes():
            return b"png"

    monkeypatch.setattr("pbench.env.console.PortalConsole", FakeConsole)
    monkeypatch.setattr("pbench.env.window.PortalWindowController", FakeControl)
    monkeypatch.setattr("cv2.imencode", lambda *_args: (True, FakeEncoded()))
    monkeypatch.setattr(server.time, "sleep", lambda duration: events.append(("sleep", duration)))

    result = server.capture_current_game_png(
        "PORTAL 2 - Direct3D 9", host="127.0.0.1", port=2000
    )

    assert result == b"png"
    assert events[1:4] == [
        ("send", "gameui_hide"),
        ("send", "setpause"),
        ("command", "echo PBENCH_WEB_CAPTURE_READY", {"timeout": 3.0}),
    ]
    assert events.index(("send", "setpause")) < events.index(("capture", (960, 540)))
