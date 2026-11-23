"""Platform boundary for Portal window, input, and capture operations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class WindowRect:
    """A window rectangle expressed in physical screen pixels."""

    left: int
    top: int
    width: int
    height: int


@runtime_checkable
class DisplaySession(Protocol):
    """Own or reference the display resources used by one Portal runtime."""

    @property
    def display_id(self) -> int: ...

    @property
    def display_str(self) -> str: ...

    def start(self) -> None: ...

    def start_vnc_server(self, port: int | None = None) -> int: ...

    def close(self) -> None: ...


@runtime_checkable
class WindowBackend(Protocol):
    """Operations for resolving and managing the Portal game window."""

    @property
    def window_handle(self) -> Any: ...

    @property
    def screen_width(self) -> int: ...

    @property
    def screen_height(self) -> int: ...

    def activate_window(self) -> None: ...

    def get_window_rect(self) -> WindowRect: ...


@runtime_checkable
class InputBackend(Protocol):
    """Keyboard and mouse injection required by ``PortalWindowController``."""

    def move_mouse(self, du: int, dv: int) -> None: ...

    def mouse_click(self, button: int) -> None: ...

    def mouse_down(self, button: int) -> None: ...

    def mouse_up(self, button: int) -> None: ...

    def key_tap(self, key: str) -> None: ...

    def key_down(self, key: str) -> None: ...

    def key_up(self, key: str) -> None: ...


@runtime_checkable
class CaptureBackend(Protocol):
    """Capture the Portal client area as an OpenCV-style BGR image."""

    def capture_window_bgr(self, image_size: tuple[int, int]) -> Any: ...


@runtime_checkable
class PortalPlatformBackend(WindowBackend, InputBackend, CaptureBackend, Protocol):
    """Complete platform service consumed by ``PortalWindowController``."""

    @property
    def platform_name(self) -> str: ...


__all__ = [
    "CaptureBackend",
    "DisplaySession",
    "InputBackend",
    "PortalPlatformBackend",
    "WindowBackend",
    "WindowRect",
]
