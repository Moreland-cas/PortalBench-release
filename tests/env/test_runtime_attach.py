from __future__ import annotations

from types import SimpleNamespace

import pytest

from pbench.env.runtime import PortalRuntime
from pbench.env.platform import WindowRect


class FakeDisplaySession:
    display_id = 0
    display_str = "windows"

    def __init__(self):
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def start_vnc_server(self, _port=None):
        raise AssertionError("VNC server should not start in attach tests")

    def close(self):
        self.closed = True


class FakeConsole:
    def __init__(self):
        self.commands: list[str] = []
        self.closed = False

    def command(self, command, timeout=5.0):
        del timeout
        self.commands.append(command)
        return ""

    def close(self):
        self.closed = True


class FakeController:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.release_count = 0

    def release_all(self):
        self.release_count += 1

    def get_window_rect(self):
        return WindowRect(10, 20, 1280, 720)


def attach_cfg(**overrides):
    values = {
        "launch_game": False,
        "display_backend": "windows",
        "window_title": "PORTAL 2 - Direct3D 9",
        "portal_netconport": 2000,
        "console_connect_timeout": 1.0,
        "console_retry_interval": 0.1,
        "enable_vnc_server": False,
        "dbg": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_attach_mode_builds_services_without_starting_or_owning_game(monkeypatch):
    display = FakeDisplaySession()
    console = FakeConsole()
    controllers = []

    def controller_factory(**kwargs):
        controller = FakeController(**kwargs)
        controllers.append(controller)
        return controller

    def fail_start(_self):
        raise AssertionError("attach mode must not call _start_game")

    monkeypatch.setattr(PortalRuntime, "_start_game", fail_start)
    env = PortalRuntime(
        attach_cfg(),
        display_session=display,
        console_factory=lambda **_kwargs: console,
        controller_factory=controller_factory,
        sleep=lambda _seconds: None,
    )

    assert env.game_proc is None
    assert env.use_speedhack is False
    assert display.started
    assert controllers[0].kwargs["window_title"] == "PORTAL 2 - Direct3D 9"
    assert controllers[0].kwargs["display_id"] == 0
    assert "m_rawinput 1" in console.commands
    assert "sensitivity 3" in console.commands
    assert "m_yaw 0.022" in console.commands
    assert "hud_quickinfo 0" in console.commands
    assert "sv_player_collide_with_laser 0" in console.commands
    assert "sv_autosave 0" in console.commands

    env.close()

    assert console.closed
    assert controllers[0].release_count == 1
    assert display.closed
    assert env.game_proc is None


def test_console_timeout_cleans_display_resources():
    display = FakeDisplaySession()
    attempts = 0

    def failing_console(**_kwargs):
        nonlocal attempts
        attempts += 1
        raise ConnectionRefusedError("not listening")

    with pytest.raises(TimeoutError, match="127.0.0.1:2000"):
        PortalRuntime(
            attach_cfg(console_connect_timeout=0),
            display_session=display,
            console_factory=failing_console,
            controller_factory=FakeController,
            sleep=lambda _seconds: None,
        )

    assert attempts == 1
    assert display.closed


def test_attach_mode_rejects_speedhack():
    with pytest.raises(ValueError, match="requires PortalRuntime to launch"):
        PortalRuntime(attach_cfg(use_speedhack=True))


def test_attach_mode_rejects_vnc_server_on_non_xvfb_backend():
    with pytest.raises(ValueError, match="enable_vnc_server"):
        PortalRuntime(attach_cfg(enable_vnc_server=True))


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("console_connect_timeout", -1, "non-negative"),
        ("console_retry_interval", 0, "positive"),
    ],
)
def test_attach_rejects_invalid_console_retry_configuration(field, value, message):
    with pytest.raises(ValueError, match=message):
        PortalRuntime(attach_cfg(**{field: value}))
