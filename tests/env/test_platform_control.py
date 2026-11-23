from __future__ import annotations

import pytest

from pbench.env.input import KeyboardMouseController
from pbench.env.window import PortalWindowController
from pbench.env.platform import WindowRect


class FakePlatformBackend:
    platform_name = "fake"
    window_handle = 1234
    screen_width = 1280
    screen_height = 720

    def __init__(self):
        self.calls: list[tuple[object, ...]] = []
        self.capture_result = object()

    def activate_window(self) -> None:
        self.calls.append(("activate_window",))

    def get_window_rect(self) -> WindowRect:
        self.calls.append(("get_window_rect",))
        return WindowRect(10, 20, 1280, 720)

    def move_mouse(self, du: int, dv: int) -> None:
        self.calls.append(("move_mouse", du, dv))

    def mouse_click(self, button: int) -> None:
        self.calls.append(("mouse_click", button))

    def mouse_down(self, button: int) -> None:
        self.calls.append(("mouse_down", button))

    def mouse_up(self, button: int) -> None:
        self.calls.append(("mouse_up", button))

    def key_tap(self, key: str) -> None:
        self.calls.append(("key_tap", key))

    def key_down(self, key: str) -> None:
        self.calls.append(("key_down", key))

    def key_up(self, key: str) -> None:
        self.calls.append(("key_up", key))

    def capture_window_bgr(self, image_size: tuple[int, int]):
        self.calls.append(("capture_window_bgr", image_size))
        return self.capture_result


def make_controller() -> tuple[PortalWindowController, FakePlatformBackend]:
    backend = FakePlatformBackend()
    controller = PortalWindowController(display_id=0, dbg=False, backend=backend)
    return controller, backend


def test_controller_exposes_platform_neutral_window_operations():
    controller, backend = make_controller()

    controller.activate_window()
    assert controller.get_window_rect() == WindowRect(10, 20, 1280, 720)
    assert controller.capture_window_bgr((640, 360)) is backend.capture_result
    assert backend.calls == [
        ("activate_window",),
        ("get_window_rect",),
        ("capture_window_bgr", (640, 360)),
    ]


def test_controller_preserves_keyboard_action_semantics():
    window, backend = make_controller()
    controller = window.input

    controller.start_moving_w()
    controller.end_moving_w()
    controller.tap_moving_w()
    controller.start_moving_a()
    controller.end_moving_a()
    controller.tap_moving_a()
    controller.start_moving_s()
    controller.end_moving_s()
    controller.tap_moving_s()
    controller.start_moving_d()
    controller.end_moving_d()
    controller.tap_moving_d()
    controller.start_interact()
    controller.end_interact()
    controller.interact()
    controller.jump()
    controller.start_duck()
    controller.end_duck()

    assert backend.calls == [
        ("key_down", "w"),
        ("key_up", "w"),
        ("key_tap", "w"),
        ("key_down", "a"),
        ("key_up", "a"),
        ("key_tap", "a"),
        ("key_down", "s"),
        ("key_up", "s"),
        ("key_tap", "s"),
        ("key_down", "d"),
        ("key_up", "d"),
        ("key_tap", "d"),
        ("key_down", "e"),
        ("key_up", "e"),
        ("key_down", "e"),
        ("key_up", "e"),
        ("key_down", "space"),
        ("key_up", "space"),
        ("key_down", "ctrl"),
        ("key_up", "ctrl"),
    ]


def test_controller_preserves_mouse_action_semantics():
    window, backend = make_controller()
    controller = window.input

    controller.move_mouse(12.8, -4.2)
    controller.shoot_left()
    controller.start_shoot_left()
    controller.end_shoot_left()
    controller.shoot_right()
    controller.start_shoot_right()
    controller.end_shoot_right()
    controller.toggle_zoom()
    controller.start_toggle_zoom()
    controller.end_toggle_zoom()

    assert backend.calls == [
        ("move_mouse", 12, -4),
        ("mouse_down", 1),
        ("mouse_up", 1),
        ("mouse_down", 1),
        ("mouse_up", 1),
        ("mouse_down", 3),
        ("mouse_up", 3),
        ("mouse_down", 3),
        ("mouse_up", 3),
        ("mouse_click", 2),
        ("mouse_down", 2),
        ("mouse_up", 2),
    ]


def test_release_all_unconditionally_releases_every_supported_input():
    window, backend = make_controller()
    controller = window.input

    controller.release_all()

    assert backend.calls == [
        ("key_up", "w"),
        ("key_up", "a"),
        ("key_up", "s"),
        ("key_up", "d"),
        ("key_up", "e"),
        ("key_up", "space"),
        ("key_up", "ctrl"),
        ("mouse_up", 1),
        ("mouse_up", 3),
        ("mouse_up", 2),
    ]


@pytest.mark.parametrize("action,kind,button", [
    ("shoot_left", "mouse", 1),
    ("shoot_right", "mouse", 3),
    ("interact", "key", "e"),
    ("jump", "key", "space"),
])
@pytest.mark.parametrize("interrupted", [False, True])
def test_action_holds_input_and_always_releases(monkeypatch, action, kind, button, interrupted):
    backend = FakePlatformBackend()
    controller = KeyboardMouseController(backend, dbg=False)

    def wait(duration):
        backend.calls.append(("sleep", duration))
        if interrupted:
            raise RuntimeError("interrupted")

    monkeypatch.setattr("pbench.env.input.time.sleep", wait)
    if interrupted:
        with pytest.raises(RuntimeError, match="interrupted"):
            getattr(controller, action)()
    else:
        getattr(controller, action)()
    assert backend.calls == [
        (kind + "_down", button),
        ("sleep", 0.1),
        (kind + "_up", button),
    ]
