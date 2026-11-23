"""X11 implementation of the Portal platform boundary."""

from __future__ import annotations

import socket
import subprocess
import time
from typing import Any, Callable

from pbench.env.platform.base import WindowRect


PopenFactory = Callable[..., Any]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _stop_process(process: Any, *, timeout: float) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
    except (ProcessLookupError, ChildProcessError):
        pass


class LinuxDesktopDisplaySession:
    """Reference an existing X11 display and own its optional VNC server."""

    def __init__(
        self,
        display_id: int = 0,
        *,
        popen_factory: PopenFactory = subprocess.Popen,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._display_id = int(display_id)
        self._popen = popen_factory
        self._sleep = sleep
        self.x11vnc_proc = None

    @property
    def display_id(self) -> int:
        return self._display_id

    @property
    def display_str(self) -> str:
        return f":{self.display_id}"

    def start(self) -> None:
        """The desktop already exists, so there is nothing to start."""

    def start_vnc_server(self, port: int | None = None) -> int:
        """Serve this display over VNC with x11vnc; return the bound port.

        The server is view-only and unauthenticated; prefer an SSH tunnel on
        shared networks. ``port=None`` asks the OS for a free port.
        """
        if port is None:
            port = _find_free_port()
        self.x11vnc_proc = self._popen(
            [
                "x11vnc",
                "-display",
                self.display_str,
                "-scale",
                "2",
                "-rfbport",
                str(port),
                "-viewonly",
            ]
        )
        print(
            f"[vnc] x11vnc serving display {self.display_str} on port {port} "
            f"(view-only, no password); connect a VNC client to this host at "
            f"port {port}, or tunnel with ssh -L {port}:127.0.0.1:{port}",
            flush=True,
        )
        return port

    def close(self) -> None:
        _stop_process(self.x11vnc_proc, timeout=3)


class XvfbDisplaySession(LinuxDesktopDisplaySession):
    """Own an isolated Xvfb display and its optional VNC server."""

    def __init__(
        self,
        display_id: int,
        *,
        width: int,
        height: int,
        color_depth: int = 24,
        popen_factory: PopenFactory = subprocess.Popen,
        sleep: Callable[[float], None] = time.sleep,
    ):
        super().__init__(display_id, popen_factory=popen_factory, sleep=sleep)
        self.width = int(width)
        self.height = int(height)
        self.color_depth = int(color_depth)
        self.xvfb_proc = None

    def start(self) -> None:
        self.xvfb_proc = self._popen(
            [
                "Xvfb",
                self.display_str,
                "-screen",
                "0",
                f"{self.width}x{self.height}x{self.color_depth}",
                "-ac",
            ]
        )
        self._sleep(1)
        if self.xvfb_proc.poll() is not None:
            raise RuntimeError(f"Xvfb failed to start on {self.display_str}; refusing to use an existing display")

    def close(self) -> None:
        super().close()
        _stop_process(self.xvfb_proc, timeout=5)


class X11PortalBackend:
    """Preserve the existing python-libxdo/Xlib Portal control behavior."""

    platform_name = "x11"

    def __init__(
        self,
        display_id: int,
        *,
        window_title: str | None = None,
        window_class: str | None = None,
        window_classname: str | None = None,
        dbg: bool = True,
    ):
        # Keep optional, platform-specific dependencies out of module import.
        from Xlib import display
        from xdo import Xdo

        self.dbg = dbg
        self.display_id = display_id
        self.display_str = f":{display_id}"
        self.window_title = window_title
        self.window_class = window_class
        self.window_classname = window_classname
        self.xdo = Xdo(display=self.display_str)
        self._window_handle = self._resolve_window_handle()

        xdisplay = display.Display(self.display_str)
        self._screen_height = int(xdisplay.screen().height_in_pixels)
        self._screen_width = int(xdisplay.screen().width_in_pixels)

    @property
    def window_handle(self) -> Any:
        return self._window_handle

    @property
    def screen_width(self) -> int:
        return self._screen_width

    @property
    def screen_height(self) -> int:
        return self._screen_height

    def _resolve_window_handle(self) -> Any:
        """Resolve by selectors first, then fall back to the focused window."""
        candidates = []
        has_selector = bool(
            self.window_title or self.window_class or self.window_classname
        )
        winname = (
            self.window_title.encode()
            if isinstance(self.window_title, str)
            else self.window_title
        )
        winclass = (
            self.window_class.encode()
            if isinstance(self.window_class, str)
            else self.window_class
        )
        winclassname = (
            self.window_classname.encode()
            if isinstance(self.window_classname, str)
            else self.window_classname
        )

        if has_selector:
            try:
                candidates = self.xdo.search_windows(
                    winname=winname,
                    winclass=winclass,
                    winclassname=winclassname,
                    only_visible=False,
                ) or []
            except Exception as exc:
                if self.dbg:
                    print(f"pcontroller: search_windows failed: {exc}")

        if candidates:
            handle = candidates[0]
            if self.dbg:
                try:
                    name = self.xdo.get_window_name(handle)
                except Exception:
                    name = None
                print(f"pcontroller: resolved window handle={handle} name={name!r}")
            return handle

        if has_selector:
            raise RuntimeError(
                "failed to resolve requested window: "
                f"display={self.display_str}, "
                f"title={self.window_title!r}, "
                f"class={self.window_class!r}, "
                f"classname={self.window_classname!r}"
            )

        handle = None
        try:
            handle = self.xdo.get_focused_window()
        except Exception as exc:
            if self.dbg:
                print(f"pcontroller: get_focused_window failed: {exc}")

        if handle is None:
            raise RuntimeError(
                "failed to resolve window handle: "
                f"display={self.display_str}, "
                f"title={self.window_title!r}, "
                f"class={self.window_class!r}, "
                f"classname={self.window_classname!r}"
            )
        return handle

    def activate_window(self) -> None:
        self.xdo.raise_window(self.window_handle)
        self.xdo.activate_window(self.window_handle)
        self.xdo.focus_window(self.window_handle)

    def get_window_rect(self) -> WindowRect:
        location = self.xdo.get_window_location(self.window_handle)
        size = self.xdo.get_window_size(self.window_handle)
        return WindowRect(
            left=int(location.x),
            top=int(location.y),
            width=int(size.width),
            height=int(size.height),
        )

    def move_mouse(self, du: int, dv: int) -> None:
        # Preserve the original Xvfb behavior exactly: relative movement for
        # view control followed by an absolute reset to the display center.
        self.xdo.move_mouse_relative(x=int(du), y=int(dv))
        self.xdo.move_mouse(x=self.screen_width // 2, y=self.screen_height // 2)

    def mouse_click(self, button: int) -> None:
        self.xdo.click_window(self.window_handle, button)

    def mouse_down(self, button: int) -> None:
        self.xdo.mouse_down(self.window_handle, button)

    def mouse_up(self, button: int) -> None:
        self.xdo.mouse_up(self.window_handle, button)

    def key_tap(self, key: str) -> None:
        self.xdo.send_keysequence_window(self.window_handle, key.encode(), 0)

    def key_down(self, key: str) -> None:
        self.xdo.send_keysequence_window_down(self.window_handle, key.encode(), 0)

    def key_up(self, key: str) -> None:
        self.xdo.send_keysequence_window_up(self.window_handle, key.encode(), 0)

    def capture_window_bgr(self, image_size: tuple[int, int]) -> Any:
        import cv2
        import mss
        import numpy as np

        width, height = image_size
        rect = self.get_window_rect()
        monitor = {
            "left": rect.left,
            "top": rect.top,
            "width": rect.width,
            "height": rect.height,
        }
        if rect.width <= 0 or rect.height <= 0:
            raise RuntimeError(f"invalid game window capture region: {monitor!r}")

        with mss.mss(display=self.display_str) as sct:
            bgra = np.array(sct.grab(monitor))
        bgr = bgra[..., :3]
        if bgr.shape[1] != width or bgr.shape[0] != height:
            bgr = cv2.resize(bgr, (width, height), interpolation=cv2.INTER_AREA)
        return bgr


__all__ = [
    "LinuxDesktopDisplaySession",
    "X11PortalBackend",
    "XvfbDisplaySession",
]
