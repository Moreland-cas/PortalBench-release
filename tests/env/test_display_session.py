from __future__ import annotations

from types import SimpleNamespace

import pytest

from pbench.env.platform import (
    LinuxDesktopDisplaySession,
    WindowsDesktopDisplaySession,
    XvfbDisplaySession,
)
from pbench.env.runtime import PortalRuntime


class FakeProcess:
    def __init__(self):
        self.running = True
        self.terminated = False
        self.killed = False
        self.wait_timeouts: list[float] = []

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.terminated = True
        self.running = False

    def wait(self, timeout):
        self.wait_timeouts.append(timeout)

    def kill(self):
        self.killed = True
        self.running = False


class FakePopen:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.processes: list[FakeProcess] = []

    def __call__(self, command, **_kwargs):
        self.calls.append(command)
        process = FakeProcess()
        self.processes.append(process)
        return process


def test_linux_desktop_session_reuses_existing_display():
    popen = FakePopen()
    session = LinuxDesktopDisplaySession(
        3,
        popen_factory=popen,
        sleep=lambda _seconds: None,
    )

    session.start()
    assert session.display_id == 3
    assert session.display_str == ":3"
    assert popen.calls == []

    session.close()
    assert popen.calls == []


def test_xvfb_session_owns_xvfb_and_optional_vnc_server():
    popen = FakePopen()
    sleeps: list[float] = []
    session = XvfbDisplaySession(
        99,
        width=1280,
        height=720,
        popen_factory=popen,
        sleep=sleeps.append,
    )

    session.start()
    session.start_vnc_server(5905)

    assert popen.calls == [
        ["Xvfb", ":99", "-screen", "0", "1280x720x24", "-ac"],
        [
            "x11vnc",
            "-display",
            ":99",
            "-scale",
            "2",
            "-rfbport",
            "5905",
            "-viewonly",
        ],
    ]
    assert sleeps == [1]

    session.close()
    assert all(process.terminated for process in popen.processes)
    assert [process.wait_timeouts for process in popen.processes] == [
        [5],
        [3],
    ]


def test_xvfb_session_vnc_server_auto_picks_and_prints_free_port(capsys):
    popen = FakePopen()
    session = XvfbDisplaySession(
        99,
        width=1280,
        height=720,
        popen_factory=popen,
        sleep=lambda _seconds: None,
    )

    port = session.start_vnc_server()

    (x11vnc_call,) = [call for call in popen.calls if call[0] == "x11vnc"]
    assert int(x11vnc_call[x11vnc_call.index("-rfbport") + 1]) == port
    assert 0 < port < 65536
    output = capsys.readouterr().out
    assert f"port {port}" in output
    assert "view-only" in output

    session.close()


def make_game_cfg(**overrides):
    values = {
        "display_backend": "xvfb",
        "xvfb_display_id": 99,
        "xvfb_screen_width": 1280,
        "xvfb_screen_height": 720,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_uninitialized_env(cfg):
    env = PortalRuntime.__new__(PortalRuntime)
    env.xvfb_display_id = cfg.xvfb_display_id
    env.xvfb_screen_width = cfg.xvfb_screen_width
    env.xvfb_screen_height = cfg.xvfb_screen_height
    return env


def test_portal_game_env_defaults_to_xvfb_display_session():
    cfg = make_game_cfg()
    env = make_uninitialized_env(cfg)

    session = env._make_display_session(cfg)

    assert isinstance(session, XvfbDisplaySession)
    assert session.display_id == 99
    assert session.width == 1280
    assert session.height == 720


def test_portal_game_env_can_use_existing_linux_desktop():
    cfg = make_game_cfg(display_backend="desktop", display_id=2)
    env = make_uninitialized_env(cfg)

    session = env._make_display_session(cfg)

    assert type(session) is LinuxDesktopDisplaySession
    assert session.display_id == 2


def test_portal_game_env_rejects_unknown_display_backend():
    cfg = make_game_cfg(display_backend="unknown")
    env = make_uninitialized_env(cfg)

    with pytest.raises(ValueError, match="display_backend"):
        env._make_display_session(cfg)


def test_portal_game_env_can_attach_to_an_existing_windows_desktop():
    cfg = make_game_cfg(display_backend="windows")
    env = make_uninitialized_env(cfg)
    env.dbg = False

    session = env._make_display_session(cfg)

    assert isinstance(session, WindowsDesktopDisplaySession)
    assert session.display_id == 0
    assert session.display_str == "windows"
