from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pbench.env import runtime
from pbench.env.runtime import PortalRuntime


class FakeProcess:
    pid = 1234

    def poll(self):
        return 0


class RecordingPopen:
    def __init__(self):
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return FakeProcess()


class FakeConsole:
    def __init__(self):
        self.commands = []

    def command(self, command):
        self.commands.append(command)


class FakeSpeedHackClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.pause_count = 0
        self.resume_count = 0
        self.close_count = 0

    def pause(self):
        self.pause_count += 1

    def resume(self):
        self.resume_count += 1

    def close(self):
        self.close_count += 1


def make_launch_env(*, use_speedhack: bool):
    env = PortalRuntime.__new__(PortalRuntime)
    env.game_folder = "/portal"
    env.display_str = ":99"
    env.display_id = 99
    env.portal_netconport = 2000
    env.vnc_server_port = 5900
    env.gpu = None
    env.use_speedhack = use_speedhack
    env.sock_path = None
    env.speedhack_client = None
    env._popen_factory = RecordingPopen()
    env._speedhack_client_factory = None
    return env


def test_native_launch_is_default_and_does_not_load_speedhack(monkeypatch):
    monkeypatch.delenv("LD_PRELOAD", raising=False)
    monkeypatch.delenv("XSH_SOCKET", raising=False)
    monkeypatch.setenv("PBENCH_PORT_SHIM", "0")
    env = make_launch_env(use_speedhack=False)
    env._find_portal_process_id = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        AssertionError("native launch must not search for the Portal process")
    )

    env._start_game()

    command, kwargs = env._popen_factory.calls[0]
    assert command == [str(Path("/portal") / "start"), "2000"]
    assert kwargs["env"]["DISPLAY"] == ":99"
    assert "LD_PRELOAD" not in kwargs["env"]
    assert "XSH_SOCKET" not in kwargs["env"]
    assert env.speedhack_client is None
    assert env.sock_path is None


def test_native_launch_preloads_port_shim_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("LD_PRELOAD", raising=False)
    monkeypatch.delenv("XSH_SOCKET", raising=False)
    monkeypatch.delenv("PBENCH_PORT_SHIM", raising=False)
    shim = tmp_path / "libportshim32.so"
    shim.write_bytes(b"")
    monkeypatch.setattr(runtime, "_port_shim_path", lambda: shim)
    env = make_launch_env(use_speedhack=False)
    env._find_portal_process_id = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        AssertionError("native launch must not search for the Portal process")
    )

    env._start_game()

    command, kwargs = env._popen_factory.calls[0]
    assert command == [str(Path("/portal") / "start"), "2000"]
    assert kwargs["env"]["LD_PRELOAD"] == str(shim)
    assert "XSH_SOCKET" not in kwargs["env"]


def test_speedhack_launch_injects_preload_and_builds_client(monkeypatch):
    monkeypatch.delenv("LD_PRELOAD", raising=False)
    monkeypatch.delenv("XSH_SOCKET", raising=False)
    monkeypatch.setenv("PBENCH_PORT_SHIM", "0")
    env = make_launch_env(use_speedhack=True)
    env._find_portal_process_id = lambda parent_pid, timeout: 4321
    created_clients = []

    def client_factory(**kwargs):
        client = FakeSpeedHackClient(**kwargs)
        created_clients.append(client)
        return client

    env._speedhack_client_factory = client_factory

    env._start_game()

    _, kwargs = env._popen_factory.calls[0]
    assert kwargs["env"]["LD_PRELOAD"].endswith("libxspeedhack32.so")
    assert kwargs["env"]["XSH_SOCKET"] == env.sock_path
    assert created_clients[0].kwargs == {
        "sock_path": env.sock_path,
        "process_id": 4321,
    }
    assert env.speedhack_client is created_clients[0]


def test_portal_process_lookup_uses_injected_clock_and_bounded_sleep(monkeypatch):
    class Clock:
        now = 0.0

        def __call__(self):
            return self.now

    class Process:
        pid = 1234

        def name(self):
            return "launcher"

        def children(self, recursive):
            assert recursive is True
            return []

    class PsutilError(Exception):
        pass

    clock = Clock()
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock.now += seconds

    fake_psutil = SimpleNamespace(
        Process=lambda _pid: Process(),
        Error=PsutilError,
        NoSuchProcess=PsutilError,
    )
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    env = PortalRuntime.__new__(PortalRuntime)
    env._monotonic = clock
    env._sleep = sleep

    with pytest.raises(TimeoutError, match="Portal process not found"):
        env._find_portal_process_id(1234, timeout=0.12)

    assert sleeps == [0.05, 0.05, pytest.approx(0.02)]


def test_pause_uses_game_console_by_default():
    env = PortalRuntime.__new__(PortalRuntime)
    env.use_speedhack = False
    env.speedhack_client = None
    env._pconsole = FakeConsole()

    env.setpause()
    env.resume()

    assert env._pconsole.commands == ["setpause", "unpause"]

    env.toggle_pause()
    assert env._pconsole.commands[-1] == "pause"


def test_unchecked_map_helpers_only_send_console_commands():
    env = PortalRuntime.__new__(PortalRuntime)
    env._pconsole = FakeConsole()

    env.load_map_unchecked("pbench/test-map")
    env.reload_map_unchecked()

    assert env._pconsole.commands == ["map pbench/test-map", "reload"]


def test_pause_can_use_speedhack_explicitly():
    env = PortalRuntime.__new__(PortalRuntime)
    env.use_speedhack = True
    env._pconsole = FakeConsole()
    env.speedhack_client = FakeSpeedHackClient()

    env.setpause()
    env.resume()

    assert env.speedhack_client.pause_count == 1
    assert env.speedhack_client.resume_count == 1
    assert env._pconsole.commands == []


def test_runtime_exposes_rgb_capture_and_high_level_controller_factory():
    env = PortalRuntime.__new__(PortalRuntime)
    bgr = np.zeros((2, 3, 3), dtype=np.uint8)
    rgb = np.ones((2, 3, 3), dtype=np.uint8)
    env.capture_rgb = lambda: rgb
    env._pcontrol = object()
    env._pconsole = object()
    created = []

    def factory(pcontrol, pconsole, *, config):
        created.append((pcontrol, pconsole, config))
        return "api-controller"

    rendered_rgb = env.capture_rgb()
    assert np.array_equal(rendered_rgb, rgb)
    assert np.shares_memory(rendered_rgb, rgb)
    assert env.create_game_controller(
        config="control-config",
        controller_factory=factory,
    ) == "api-controller"
    assert created == [(env._pcontrol, env._pconsole, "control-config")]


def test_runtime_can_disable_controller_vscript_preload():
    env = PortalRuntime.__new__(PortalRuntime)
    env._pcontrol = object()
    env._pconsole = object()
    created = []

    def factory(pcontrol, pconsole, *, config, ensure_vscript):
        created.append((pcontrol, pconsole, config, ensure_vscript))
        return "api-controller"

    assert env.create_game_controller(
        controller_factory=factory,
        ensure_vscript=False,
    ) == "api-controller"
    assert created == [(env._pcontrol, env._pconsole, None, False)]
