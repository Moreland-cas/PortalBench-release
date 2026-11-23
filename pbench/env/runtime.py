"""Cross-platform Portal runtime with optional managed Linux launching."""

from __future__ import annotations

import os
import logging
import math
import subprocess
import sys
import time
from pathlib import Path

from pbench.env.platform import (
    DisplaySession,
    LinuxDesktopDisplaySession,
    WindowsDesktopDisplaySession,
    XvfbDisplaySession,
)
from pbench.env.console import PortalConsole
from pbench.env.settings import configure_game_environment
from pbench.env.window import PortalWindowController
from pbench.profile import profile_section


_LOGGER = logging.getLogger(__name__)
_PAUSE_TIME_MARKER = "__PBENCH_PAUSE_TIME__"


def _port_shim_path() -> Path:
    return (Path(__file__).resolve().parent / "portshim" / "build" / "libportshim32.so").resolve()


class PortalRuntime:
    """Attach to or launch Portal through one cross-platform runtime.

    Native deterministic Portal console setpause/unpause is the default on
    every platform.
    ``use_speedhack`` is an explicit opt-in for managed Linux launches only.
    ``enable_vnc_server`` serves the managed Xvfb display over VNC (x11vnc,
    view-only, no password) and is supported only with the xvfb backend.
    """

    def __init__(
        self,
        cfg,
        *,
        display_session: DisplaySession | None = None,
        platform_backend=None,
        console_factory=PortalConsole,
        controller_factory=PortalWindowController,
        popen_factory=subprocess.Popen,
        speedhack_client_factory=None,
        sleep=time.sleep,
        monotonic=time.monotonic,
    ):
        super().__init__()
        self.launch_game = bool(getattr(cfg, "launch_game", True))
        self.game_folder = getattr(cfg, "game_folder", None)

        # Optional single-GPU placement (runtime YAML ``gpu:`` or a parallel
        # slot's assignment). Exported to the game's ``start`` script as
        # PBENCH_GPU, which rootlessly hides the other /dev/nvidiaN nodes;
        # start scripts without that support just ignore the variable.
        self.gpu = getattr(cfg, "gpu", None)
        if self.gpu is not None:
            self.gpu = int(self.gpu)
            if self.gpu < 0:
                raise ValueError("gpu must be a non-negative GPU index")

        # Retain legacy Xvfb config names as defaults, but desktop sessions do
        # not require callers to provide Xvfb-specific fields.
        self.xvfb_display_id = int(getattr(cfg, "xvfb_display_id", 99))
        self.portal_netconport = cfg.portal_netconport
        
        # Engine capture resolution is benchmark identity and lives in the
        # frozen profile; runtime YAMLs cannot override it (a different size
        # changes what every observation and annotation means).
        _capture = profile_section("image")
        self.xvfb_screen_width = int(_capture["capture_width"])
        self.xvfb_screen_height = int(_capture["capture_height"])
        
        self.enable_vnc_server = bool(getattr(cfg, "enable_vnc_server", False))
        self.vnc_server_port = getattr(cfg, "vnc_server_port", None)
        if self.vnc_server_port is not None:
            self.vnc_server_port = int(self.vnc_server_port)
        self.dbg = bool(getattr(cfg, "dbg", False))

        self.use_speedhack = bool(getattr(cfg, "use_speedhack", False))
        self.window_title = getattr(cfg, "window_title", None)
        self.platform_backend = platform_backend
        self.console_connect_timeout = float(
            getattr(cfg, "console_connect_timeout", 30.0)
        )
        self.console_retry_interval = float(
            getattr(cfg, "console_retry_interval", 0.5)
        )
        if self.console_connect_timeout < 0:
            raise ValueError("console_connect_timeout must be non-negative")
        if self.console_retry_interval <= 0:
            raise ValueError("console_retry_interval must be positive")
        self._console_factory = console_factory
        self._controller_factory = controller_factory
        self._popen_factory = popen_factory
        self._speedhack_client_factory = speedhack_client_factory
        self._sleep = sleep
        self._monotonic = monotonic

        if sys.platform == "win32" and self.launch_game:
            raise ValueError(
                "Windows game launching is not implemented; start Portal 2 "
                "manually and set launch_game=False"
            )
        if not self.launch_game and self.use_speedhack:
            raise ValueError(
                "use_speedhack requires PortalRuntime to launch the game"
            )
        if self.use_speedhack and not sys.platform.startswith("linux"):
            raise ValueError("use_speedhack is supported only for managed Linux games")
        
        # if not cfg.log_dir:
        #     self.log_dir = "./"
        # else:
        #     self.log_dir = cfg.log_dir
        
        self.game_proc = None
        self.speedhack_client = None
        self.sock_path = None

        # The display provider owns either an existing desktop DISPLAY or a
        # managed Xvfb lifecycle. Existing configs continue to default to Xvfb.
        try:
            self.display_session = display_session or self._make_display_session(cfg)
            if self.enable_vnc_server and not isinstance(
                self.display_session, XvfbDisplaySession
            ):
                raise ValueError(
                    "enable_vnc_server is only supported with the xvfb "
                    "display backend on Linux"
                )
            self.display_session.start()
            self.display_id = self.display_session.display_id
            self.display_str = self.display_session.display_str
            if self.launch_game:
                self._start_game()

            self._pconsole = self._connect_console()
            self._pcontrol = self._controller_factory(
                display_id=self.display_id,
                window_title=self.window_title,
                dbg=self.dbg,
                backend=self.platform_backend,
            )

            self._sleep(2)
            configure_game_environment(self._pconsole)

            if self.enable_vnc_server:
                self.vnc_server_port = self.display_session.start_vnc_server(
                    self.vnc_server_port
                )
        except Exception:
            self.close()
            raise

    def _connect_console(self):
        deadline = self._monotonic() + self.console_connect_timeout
        last_error = None
        while True:
            try:
                return self._console_factory(
                    host="127.0.0.1",
                    port=self.portal_netconport,
                    dbg=self.dbg,
                )
            except Exception as exc:
                last_error = exc
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "failed to connect to Portal netconsole at "
                        f"127.0.0.1:{self.portal_netconport} within "
                        f"{self.console_connect_timeout:g}s; start Portal 2 "
                        "with the matching -netconport value"
                    ) from last_error
                if self.dbg:
                    print(f"Portal netconsole connection failed: {exc}")
                self._sleep(min(self.console_retry_interval, remaining))

    def _make_display_session(self, cfg) -> DisplaySession:
        default_backend = "windows" if sys.platform == "win32" else "xvfb"
        display_backend = str(
            getattr(cfg, "display_backend", default_backend)
        ).lower()
        if display_backend == "xvfb":
            return XvfbDisplaySession(
                self.xvfb_display_id,
                width=self.xvfb_screen_width,
                height=self.xvfb_screen_height,
            )
        if display_backend in {"desktop", "x11"}:
            display_id = int(getattr(cfg, "display_id", 0))
            return LinuxDesktopDisplaySession(display_id)
        if display_backend in {"windows", "win32"}:
            return WindowsDesktopDisplaySession(dbg=self.dbg)
        raise ValueError(
            "display_backend must be one of 'xvfb', 'desktop', 'x11', "
            "'windows', or 'win32', "
            f"got {display_backend!r}"
        )

    def _find_portal_process_id(self, parent_pid, timeout=20.0):
        import psutil

        deadline = self._monotonic() + timeout
        while True:
            try:
                root = psutil.Process(parent_pid)
            except psutil.NoSuchProcess:
                raise RuntimeError(f"parent process exited: {parent_pid}")

            procs = [root]
            try:
                procs += root.children(recursive=True)
            except psutil.Error:
                pass

            for p in procs:
                pid = p.pid
                if p.name() == "portal2_linux":
                    return pid

            remaining = deadline - self._monotonic()
            if remaining <= 0:
                break
            self._sleep(min(0.05, remaining))

        raise TimeoutError(f"Portal process not found within {timeout}s (parent_pid={parent_pid})")

    def _start_game(self):
        """Start Portal, optionally with the Linux speed-control preload."""
        if not self.game_folder:
            raise ValueError("game_folder is required when launch_game=True")

        env = os.environ.copy()
        env["DISPLAY"] = self.display_str
        if self.gpu is not None:
            # Placement contract with the game's start script (see
            # docs/installation.md): the script wraps the game in a
            # user+mount namespace that hides every /dev/nvidiaN except this
            # one, so the driver enumerates exactly the requested GPU.
            from pbench.env.launch_checks import check_gpu_placement
            env["PBENCH_GPU"] = check_gpu_placement(self.game_folder, self.gpu)

        # The bind() shim keeps the engine alive when its UDP port-scan
        # windows (27015/27005/27020/47584) are exhausted by other workers;
        # without it instance #6+ segfaults in client.so on NULL sockets.
        preloads = []
        shim_path = _port_shim_path()
        if os.environ.get("PBENCH_PORT_SHIM", "1") != "0" and shim_path.exists():
            preloads.append(str(shim_path))

        if self.use_speedhack:
            lib_path = (
                Path(__file__).resolve().parent
                / "speedhack"
                / "linux"
                / "build"
                / "libxspeedhack32.so"
            ).resolve()
            self.sock_path = (
                f"/tmp/xspeedhack.{self.display_id}-{self.portal_netconport}-"
                f"{self.vnc_server_port or 0}.sock"
            )
            env["XSH_SOCKET"] = self.sock_path
            preloads.append(str(lib_path))

        if preloads:
            env["LD_PRELOAD"] = ":".join(preloads)

        cmd = [str(Path(self.game_folder) / "start"), str(self.portal_netconport)]
        self.game_proc = self._popen_factory(
            cmd,
            env=env,
            start_new_session=False,
            close_fds=True,
        )

        if self.use_speedhack:
            game_pid = self._find_portal_process_id(
                self.game_proc.pid,
                timeout=30.0,
            )
            factory = self._speedhack_client_factory
            if factory is None:
                from pbench.env.speedhack.linux.client import SpeedHackClient

                factory = SpeedHackClient
            self.speedhack_client = factory(
                sock_path=self.sock_path,
                process_id=game_pid,
            )

    def command(self, cmd_str):
        self._pconsole.command(f"{cmd_str}")

    @property
    def console(self):
        """Public console transport used by PBench session orchestration."""
        return self._pconsole

    def reload_map_unchecked(self):
        """Reload the current map without waiting for benchmark readiness."""
        self._pconsole.command("reload")
    
    def load_map_unchecked(self, map_name: str):
        """Load a map without waiting for mapspawn or bootstrapping PBench."""
        self._pconsole.command(f"map {map_name}")
    
    def capture_rgb(self):
        """Capture the current uncropped game frame as an RGB array."""
        import cv2

        rect = self._pcontrol.get_window_rect()
        bgr = self._pcontrol.capture_window_bgr((rect.width, rect.height))
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)[..., :3]

    def activate_window(self) -> None:
        """Bring the Portal window to the foreground for capture and input."""
        self._pcontrol.activate_window()

    def create_game_controller(
        self,
        *,
        config=None,
        controller_factory=None,
        ensure_vscript: bool = True,
    ):
        """Create the core game controller for this runtime.

        Keeping adapter access inside ``PortalRuntime`` lets optional agents
        use a public runtime interface instead of reaching into ``_pcontrol``
        and ``_pconsole`` themselves.
        """
        if controller_factory is None:
            from pbench.control import GameController

            controller_factory = GameController
        kwargs = {"config": config}
        # Preserve the original custom-factory call contract. Only the
        # benchmark-owned opt-out needs the new keyword; omitted means the
        # historical/default preload behavior.
        if not ensure_vscript:
            kwargs["ensure_vscript"] = False
        return controller_factory(self._pcontrol, self._pconsole, **kwargs)


    def create_timed_input_executor(self, **kwargs):
        """Create a timed executor sharing this runtime's input backend."""
        from pbench.control import TimedInputExecutor

        return TimedInputExecutor(self._pcontrol.input, **kwargs)

    def setpause(self):
        """Deterministically place the game in the paused state."""
        if self.use_speedhack:
            self._require_speedhack_client().pause()
        else:
            try:
                self._pconsole.command("setpause")
            except TimeoutError as exc:
                self._recover_setpause(exc)

    def _recover_setpause(self, original_error: TimeoutError) -> None:
        # A missing acknowledgement does not say whether setpause executed.
        # Confirm first, and replay only this deterministic, idempotent command.
        deadline = self._monotonic() + 5.0
        last_error = original_error

        def command(text):
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise TimeoutError("pause recovery deadline exhausted")
            output = self._pconsole.command(text, timeout=min(1.0, remaining))
            if self._monotonic() >= deadline:
                raise TimeoutError("pause recovery deadline exhausted")
            return output

        def game_time():
            output = command('script printl("' + _PAUSE_TIME_MARKER
                             + '" + format("%.9f", Time()))')
            values = [line[len(_PAUSE_TIME_MARKER):] for line in output.splitlines()
                      if line.startswith(_PAUSE_TIME_MARKER)]
            try:
                if len(values) != 1:
                    raise ValueError("expected one game-time marker")
                value = float(values[0])
                if not math.isfinite(value):
                    raise ValueError("non-finite game time")
                return value
            except ValueError as exc:
                raise RuntimeError("invalid game time during pause confirmation") from exc

        _LOGGER.warning("setpause acknowledgement timed out; confirming pause state")
        for attempt in range(3):
            if self._monotonic() >= deadline:
                break
            try:
                first = game_time()
                remaining = deadline - self._monotonic()
                if remaining < 0.15:
                    break
                self._sleep(0.15)
                if first == game_time():
                    _LOGGER.warning("Recovered setpause: confirmed stable game time")
                    return
            except TimeoutError as exc:
                last_error = exc
            if attempt < 2 and self._monotonic() < deadline:
                try:
                    command("setpause")
                    _LOGGER.warning("Recovered setpause: replay acknowledged")
                    return
                except TimeoutError as exc:
                    last_error = exc
        raise TimeoutError("could not confirm paused state within pause recovery limits") from last_error

    def resume(self):
        """Deterministically resume game execution."""
        if self.use_speedhack:
            self._require_speedhack_client().resume()
        else:
            self._pconsole.command("unpause")

    def toggle_pause(self):
        """Toggle native Portal pause state when that behavior is intended."""
        if self.use_speedhack:
            raise RuntimeError("toggle_pause is unavailable with speedhack")
        self._pconsole.command("pause")

    def _require_speedhack_client(self):
        client = self.speedhack_client
        if client is None:
            raise RuntimeError("speedhack is enabled but its client is unavailable")
        return client

    def close(self):
        # 清理其他资源
        pcontrol = getattr(self, "_pcontrol", None)
        if pcontrol is not None:
            try:
                pcontrol.release_all()
            except Exception as exc:
                if self.dbg:
                    print(f"failed to release Portal input during close: {exc}")

        if hasattr(self, '_pconsole'):
            try:
                self._pconsole.close()
            except Exception as exc:
                if self.dbg:
                    print(f"failed to close netconsole during close: {exc}")

        speedhack_client = getattr(self, "speedhack_client", None)
        if speedhack_client is not None:
            try:
                speedhack_client.close()
            except Exception:
                pass
            self.speedhack_client = None
        
        if self.game_proc and self.game_proc.poll() is None:
            try:
                self.game_proc.terminate()  # 发送 SIGTERM
                self.game_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.game_proc.kill()  # 如果超时,发送 SIGKILL
            except (ProcessLookupError, ChildProcessError):
                pass

        # 关闭 Portal2 的 log 文件句柄
        game_log_f = getattr(self, "_game_log_f", None)
        if game_log_f is not None:
            try:
                game_log_f.close()
            except Exception:
                pass
            self._game_log_f = None

        display_session = getattr(self, "display_session", None)
        if display_session is not None:
            try:
                display_session.close()
            except Exception as exc:
                if self.dbg:
                    print(f"failed to close display session during close: {exc}")

        sock_path = getattr(self, "sock_path", None)
        if sock_path and os.path.exists(sock_path):
            try:
                os.remove(sock_path)
            except OSError as exc:
                if self.dbg:
                    print(f"failed to remove speedhack socket during close: {exc}")
        reservation = getattr(self, "_resource_reservation", None)
        if reservation is not None:
            reservation.close()
            self._resource_reservation = None
