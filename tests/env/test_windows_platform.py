from __future__ import annotations

import pytest

from pbench.env.platform import PortalPlatformBackend, WindowRect
from pbench.env.platform.windows import (
    DEFAULT_PORTAL_WINDOW_TITLE,
    WindowsPortalBackend,
)


class FakeWin32:
    supported_keys = frozenset(
        {"w", "a", "s", "d", "e", "space", "ctrl", "escape"}
    )

    def __init__(self):
        self.hwnd = 1201
        self.foreground = self.hwnd
        self.valid = True
        self.matches = [self.hwnd]
        self.calls: list[tuple[object, ...]] = []

    def find_windows(self, *, title, class_name):
        self.calls.append(("find_windows", title, class_name))
        return list(self.matches)

    def window_title(self, hwnd):
        return DEFAULT_PORTAL_WINDOW_TITLE

    def is_window(self, hwnd):
        return self.valid and hwnd == self.hwnd

    def foreground_window(self):
        return self.foreground

    def activate_window(self, hwnd):
        self.calls.append(("activate_window", hwnd))
        self.foreground = hwnd

    def client_rect_on_screen(self, hwnd):
        self.calls.append(("client_rect_on_screen", hwnd))
        return 101, 202, 1280, 720

    def screen_width(self):
        return 2560

    def screen_height(self):
        return 1440

    def move_mouse_relative(self, du, dv):
        self.calls.append(("move_mouse_relative", du, dv))

    def mouse_button(self, button, *, down):
        self.calls.append(("mouse_button", button, down))

    def keyboard_key(self, key, *, down):
        self.calls.append(("keyboard_key", key, down))


def make_backend(win32=None):
    win32 = win32 or FakeWin32()
    backend = WindowsPortalBackend(dbg=False, win32=win32)
    win32.calls.clear()
    return backend, win32


def test_windows_backend_matches_the_known_portal_title_and_protocol():
    win32 = FakeWin32()
    backend = WindowsPortalBackend(dbg=False, win32=win32)

    assert isinstance(backend, PortalPlatformBackend)
    assert backend.window_handle == win32.hwnd
    assert backend.screen_width == 2560
    assert backend.screen_height == 1440
    assert win32.calls == [
        ("find_windows", DEFAULT_PORTAL_WINDOW_TITLE, None),
    ]
    assert DEFAULT_PORTAL_WINDOW_TITLE == "PORTAL 2 - Direct3D 9"


def test_windows_backend_uses_client_area_in_physical_screen_coordinates():
    backend, win32 = make_backend()

    assert backend.get_window_rect() == WindowRect(101, 202, 1280, 720)
    assert win32.calls == [("client_rect_on_screen", win32.hwnd)]


def test_new_input_is_blocked_when_portal_is_not_foreground():
    backend, win32 = make_backend()
    win32.foreground = 9999

    with pytest.raises(RuntimeError, match="foreground"):
        backend.key_down("w")
    with pytest.raises(RuntimeError, match="foreground"):
        backend.move_mouse(10, -5)
    with pytest.raises(RuntimeError, match="foreground"):
        backend.mouse_click(1)

    assert win32.calls == []


def test_activation_allows_keyboard_mouse_and_button_input():
    backend, win32 = make_backend()
    win32.foreground = 9999

    backend.activate_window()
    backend.key_tap("Escape")
    backend.key_down("w")
    backend.key_up("w")
    backend.move_mouse(12, -4)
    backend.mouse_click(3)

    assert win32.calls == [
        ("activate_window", win32.hwnd),
        ("keyboard_key", "escape", True),
        ("keyboard_key", "escape", False),
        ("keyboard_key", "w", True),
        ("keyboard_key", "w", False),
        ("move_mouse_relative", 12, -4),
        ("mouse_button", 3, True),
        ("mouse_button", 3, False),
    ]


def test_held_input_can_be_released_after_focus_moves_elsewhere():
    backend, win32 = make_backend()

    backend.key_down("w")
    backend.mouse_down(1)
    win32.foreground = 9999
    backend.key_up("w")
    backend.mouse_up(1)

    assert win32.calls == [
        ("keyboard_key", "w", True),
        ("mouse_button", 1, True),
        ("keyboard_key", "w", False),
        ("mouse_button", 1, False),
    ]


def test_unowned_release_is_not_injected_into_an_unrelated_foreground_app():
    backend, win32 = make_backend()
    win32.foreground = 9999

    backend.key_up("w")
    backend.mouse_up(1)

    assert win32.calls == []


def test_invalid_window_selectors_and_input_names_fail_clearly():
    win32 = FakeWin32()
    win32.matches = []
    with pytest.raises(RuntimeError, match="failed to find"):
        WindowsPortalBackend(dbg=False, win32=win32)

    backend, _ = make_backend()
    with pytest.raises(ValueError, match="keyboard"):
        backend.key_tap("tab")
    with pytest.raises(ValueError, match="mouse button"):
        backend.mouse_click(4)
