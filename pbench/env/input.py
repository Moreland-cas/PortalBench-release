"""Keyboard and mouse events shared by both action controllers."""

import math
import time

from pbench.profile import profile_section
from pbench.control.common.execution_context import check_execution, execution_sleep


_INPUT_PROFILE = profile_section(
    "input", fields=frozenset({"fire_hold_s", "use_hold_s", "jump_hold_s"})
)


class KeyboardMouseController:
    """Send input events; game timing, capture and pause belong to the caller."""

    def __init__(self, backend, *, dbg: bool = True):
        self.backend = backend
        self.dbg = dbg
        self._hold_durations = {key: float(value) for key, value in _INPUT_PROFILE.items()}
        if any(not math.isfinite(value) or value <= 0.0
               for value in self._hold_durations.values()):
            raise ValueError("input hold durations must be finite and positive")

    def _hold_key(self, key: str, duration_s: float) -> None:
        try:
            check_execution()
            self.backend.key_down(key)
            execution_sleep(duration_s)
        finally:
            self.backend.key_up(key)

    def _hold_mouse(self, button: int, duration_s: float) -> None:
        try:
            check_execution()
            self.backend.mouse_down(button)
            execution_sleep(duration_s)
        finally:
            self.backend.mouse_up(button)

    def key_down(self, key: str) -> None:
        check_execution()
        self.backend.key_down(key)

    def key_tap(self, key: str) -> None:
        check_execution()
        self.backend.key_tap(key)

    def key_up(self, key: str) -> None:
        self.backend.key_up(key)

    def mouse_down(self, button: int) -> None:
        check_execution()
        self.backend.mouse_down(button)

    def mouse_up(self, button: int) -> None:
        self.backend.mouse_up(button)

    def move_mouse(self, du, dv):
        """
        move the mouse for once relative to the current pose
        """
        if self.dbg:
            print(f"pcontroller: movem mouse du:{du} dv:{dv}")
        check_execution()
        self.backend.move_mouse(int(du), int(dv))

    def shoot_left(self):
        if self.dbg:
            print("pcontroller: shoot left")
        self._hold_mouse(1, self._hold_durations["fire_hold_s"])

    def start_shoot_left(self):
        if self.dbg:
            print("pcontroller: start shoot left")
        self.mouse_down(1)

    def end_shoot_left(self):
        if self.dbg:
            print("pcontroller: end shoot left")
        self.backend.mouse_up(1)

    def shoot_right(self):
        if self.dbg:
            print("pcontroller: shoot right")
        self._hold_mouse(3, self._hold_durations["fire_hold_s"])

    def start_shoot_right(self):
        if self.dbg:
            print("pcontroller: start shoot right")
        self.mouse_down(3)

    def end_shoot_right(self):
        if self.dbg:
            print("pcontroller: end shoot right")
        self.backend.mouse_up(3)

    def toggle_zoom(self):
        if self.dbg:
            print("pcontroller: toggle zoom")
        check_execution()
        self.backend.mouse_click(2)

    def start_toggle_zoom(self):
        if self.dbg:
            print("pcontroller: start toggle zoom")
        self.mouse_down(2)

    def end_toggle_zoom(self):
        if self.dbg:
            print("pcontroller: end toggle zoom")
        self.backend.mouse_up(2)

    def jump(self):
        if self.dbg:
            print("pcontroller: jump")
        self._hold_key("space", self._hold_durations["jump_hold_s"])

    def interact(self):
        if self.dbg:
            print("pcontroller: interact")
        self._hold_key("e", self._hold_durations["use_hold_s"])

    def start_interact(self):
        if self.dbg:
            print("pcontroller: start interact")
        self.key_down("e")

    def end_interact(self):
        if self.dbg:
            print("pcontroller: end interact")
        self.backend.key_up("e")

    def start_moving_w(self):
        if self.dbg:
            print(f"pcontroller: start moving w")
        self.key_down("w")

    def end_moving_w(self):
        if self.dbg:
            print(f"pcontroller: end moving w")
        self.backend.key_up("w")

    def tap_moving_w(self):
        """Send one complete W key press/release event to the game window."""
        if self.dbg:
            print("pcontroller: tap moving w")
        self.key_tap("w")

    def start_moving_a(self):
        if self.dbg:
            print(f"pcontroller: start moving a")
        self.key_down("a")

    def end_moving_a(self):
        if self.dbg:
            print(f"pcontroller: end moving a")
        self.backend.key_up("a")

    def tap_moving_a(self):
        """Send one complete A key press/release event to the game window."""
        if self.dbg:
            print("pcontroller: tap moving a")
        self.key_tap("a")

    def start_moving_s(self):
        if self.dbg:
            print(f"pcontroller: start moving s")
        self.key_down("s")

    def end_moving_s(self):
        if self.dbg:
            print(f"pcontroller: end moving s")
        self.backend.key_up("s")

    def tap_moving_s(self):
        """Send one complete S key press/release event to the game window."""
        if self.dbg:
            print("pcontroller: tap moving s")
        self.key_tap("s")

    def start_moving_d(self):
        if self.dbg:
            print(f"pcontroller: start moving d")
        self.key_down("d")

    def end_moving_d(self):
        if self.dbg:
            print(f"pcontroller: end moving d")
        self.backend.key_up("d")

    def tap_moving_d(self):
        """Send one complete D key press/release event to the game window."""
        if self.dbg:
            print("pcontroller: tap moving d")
        self.key_tap("d")

    def start_duck(self):
        if self.dbg:
            print("pcontroller: start duck")
        self.key_down("ctrl")

    def end_duck(self):
        if self.dbg:
            print("pcontroller: end duck")
        self.backend.key_up("ctrl")

    def release_all(self, exclude=()):
        """
        Release all inputs that may have been left down in the Portal window.
        This is intentionally independent of Converter state so it can be used
        at lifecycle boundaries such as death/respawn. ``exclude`` keeps named
        keys held, for persistent input state such as crouch mode.
        """
        if self.dbg:
            print(f"pcontroller: release all (exclude={sorted(exclude)})")
        errors = []
        for key in ("w", "a", "s", "d", "e", "space", "ctrl"):
            if key in exclude:
                continue
            try:
                self.backend.key_up(key)
            except Exception as exc:
                errors.append(exc)
        for button in (1, 3, 2):
            try:
                self.backend.mouse_up(button)
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise RuntimeError(f"failed to release input: {errors[0]}") from errors[0]
