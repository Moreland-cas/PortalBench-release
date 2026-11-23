"""Portal window operations and capture."""

import sys
from typing import Any
from pbench.env.input import KeyboardMouseController
from pbench.env.platform import PortalPlatformBackend, WindowRect


class PortalWindowController:
    def __init__(
        self,
        display_id: int | None = None,
        *,
        xvfb_display_id: int | None = None,
        window_title: str | None = None,
        window_class: str | None = None,
        window_classname: str | None = None,
        dbg: bool = True,
        backend: PortalPlatformBackend | None = None,
    ):
        """Bind a window and create the keyboard/mouse interface it shares."""
        self.dbg = dbg
        if display_id is None:
            display_id = xvfb_display_id if xvfb_display_id is not None else 99
        self.window_title = window_title
        self.window_class = window_class
        self.window_classname = window_classname
        self._bind_window(display_id, backend=backend)
        self.input = KeyboardMouseController(self.backend, dbg=dbg)

        if self.dbg:
            print(f"Find screen {self.display_str}")
        
    def _bind_window(
        self,
        display_id: int,
        *,
        backend: PortalPlatformBackend | None = None,
    ) -> None:
        self.display_id = display_id
        if backend is None:
            if sys.platform == "win32":
                from pbench.env.platform.windows import (
                    DEFAULT_PORTAL_WINDOW_TITLE,
                    WindowsPortalBackend,
                )

                backend = WindowsPortalBackend(
                    display_id,
                    window_title=self.window_title or DEFAULT_PORTAL_WINDOW_TITLE,
                    window_class=self.window_class,
                    dbg=self.dbg,
                )
            else:
                from pbench.env.platform.x11 import X11PortalBackend

                backend = X11PortalBackend(
                    display_id,
                    window_title=self.window_title,
                    window_class=self.window_class,
                    window_classname=self.window_classname,
                    dbg=self.dbg,
                )
        self.backend = backend
        self.display_str = getattr(backend, "display_str", f":{display_id}")
        self.window_handle = backend.window_handle

    def activate_window(self) -> None:
        self.backend.activate_window()

    def get_window_rect(self) -> WindowRect:
        return self.backend.get_window_rect()

    def capture_window_bgr(self, image_size: tuple[int, int]) -> Any:
        return self.backend.capture_window_bgr(image_size)
