"""Native Windows implementation of Portal window control and capture."""

from __future__ import annotations

from typing import Any

from pbench.env.platform.base import WindowRect


DEFAULT_PORTAL_WINDOW_TITLE = "PORTAL 2 - Direct3D 9"
MAPVK_VK_TO_VSC = 0


class WindowsDesktopDisplaySession:
    """Reference the current interactive Windows desktop."""

    def __init__(self, *, dbg: bool = True):
        self.dbg = dbg

    @property
    def display_id(self) -> int:
        return 0

    @property
    def display_str(self) -> str:
        return "windows"

    def start(self) -> None:
        pass

    def start_vnc_server(self, port: int | None = None) -> int:
        if self.dbg:
            print(
                "Windows desktop is already locally visible; "
                f"no VNC server was started for port {port}."
            )
        return int(port or 0)

    def close(self) -> None:
        pass


class WindowsPortalBackend:
    """Control an already-running Portal 2 window through Win32 APIs.

    Win32 injected input is system-wide rather than addressed to a
    particular HWND.  To avoid typing into an unrelated application, new
    presses and mouse movement are accepted only while the Portal window is in
    the foreground.  Releases for inputs pressed by this backend are still
    sent after focus changes so a held key cannot become stuck globally.
    """

    platform_name = "windows"
    display_str = "windows"

    def __init__(
        self,
        display_id: int = 0,
        *,
        window_title: str | None = DEFAULT_PORTAL_WINDOW_TITLE,
        window_class: str | None = None,
        window_classname: str | None = None,
        dbg: bool = True,
        require_foreground: bool = True,
        win32: Any | None = None,
    ):
        del window_classname  # X11 compatibility selector; not meaningful here.
        self.dbg = dbg
        self.display_id = int(display_id)
        self.window_title = window_title
        self.window_class = window_class
        self.require_foreground = bool(require_foreground)
        self._win32 = win32 or _PyWin32Api()
        self._window_handle = self._resolve_window_handle()
        self._screen_width = int(self._win32.screen_width())
        self._screen_height = int(self._win32.screen_height())
        self._pressed_keys: set[str] = set()
        self._pressed_buttons: set[int] = set()

    @property
    def window_handle(self) -> int:
        return self._window_handle

    @property
    def screen_width(self) -> int:
        return self._screen_width

    @property
    def screen_height(self) -> int:
        return self._screen_height

    def _resolve_window_handle(self) -> int:
        candidates = self._win32.find_windows(
            title=self.window_title,
            class_name=self.window_class,
        )
        if not candidates:
            raise RuntimeError(
                "failed to find the Portal 2 window: "
                f"title={self.window_title!r}, class={self.window_class!r}. "
                "Start the game first and use windowed or borderless mode."
            )
        if len(candidates) > 1:
            raise RuntimeError(
                "multiple Portal 2 windows matched; provide a more specific "
                f"window title or class (matches={candidates!r})"
            )
        handle = int(candidates[0])
        if self.dbg:
            print(
                "pcontroller: resolved Windows Portal window "
                f"handle={handle} title={self._win32.window_title(handle)!r}"
            )
        return handle

    def _ensure_window(self) -> None:
        if not self._win32.is_window(self.window_handle):
            raise RuntimeError("the Portal 2 window no longer exists")

    def _ensure_foreground(self) -> None:
        self._ensure_window()
        if (
            self.require_foreground
            and self._win32.foreground_window() != self.window_handle
        ):
            raise RuntimeError(
                "Portal 2 is not the foreground window; input was not sent. "
                "Call activate_window() or focus the game before controlling it."
            )

    def activate_window(self) -> None:
        self._ensure_window()
        self._win32.activate_window(self.window_handle)
        if self._win32.foreground_window() != self.window_handle:
            raise RuntimeError(
                "Windows refused to give Portal 2 foreground focus. Click the "
                "game window once, then retry."
            )

    def get_window_rect(self) -> WindowRect:
        self._ensure_window()
        left, top, width, height = self._win32.client_rect_on_screen(
            self.window_handle
        )
        if width <= 0 or height <= 0:
            raise RuntimeError(
                "Portal 2 has an empty client area; the window may be minimized"
            )
        return WindowRect(left=int(left), top=int(top), width=int(width), height=int(height))

    def move_mouse(self, du: int, dv: int) -> None:
        self._ensure_foreground()
        self._win32.move_mouse_relative(int(du), int(dv))

    def mouse_click(self, button: int) -> None:
        self._ensure_foreground()
        self._validate_button(button)
        self._win32.mouse_button(button, down=True)
        self._win32.mouse_button(button, down=False)

    def mouse_down(self, button: int) -> None:
        self._ensure_foreground()
        self._validate_button(button)
        self._win32.mouse_button(button, down=True)
        self._pressed_buttons.add(button)

    def mouse_up(self, button: int) -> None:
        self._validate_button(button)
        if button not in self._pressed_buttons:
            return
        self._win32.mouse_button(button, down=False)
        self._pressed_buttons.discard(button)

    @staticmethod
    def _validate_button(button: int) -> None:
        if button not in {1, 2, 3}:
            raise ValueError(f"unsupported mouse button: {button!r}")

    def key_tap(self, key: str) -> None:
        normalized = self._normalize_key(key)
        self._ensure_foreground()
        self._win32.keyboard_key(normalized, down=True)
        self._win32.keyboard_key(normalized, down=False)

    def key_down(self, key: str) -> None:
        normalized = self._normalize_key(key)
        self._ensure_foreground()
        self._win32.keyboard_key(normalized, down=True)
        self._pressed_keys.add(normalized)

    def key_up(self, key: str) -> None:
        normalized = self._normalize_key(key)
        if normalized not in self._pressed_keys:
            return
        self._win32.keyboard_key(normalized, down=False)
        self._pressed_keys.discard(normalized)

    def _normalize_key(self, key: str) -> str:
        normalized = str(key).casefold()
        if normalized not in self._win32.supported_keys:
            raise ValueError(f"unsupported keyboard key: {key!r}")
        return normalized

    def capture_window_bgr(self, image_size: tuple[int, int]) -> Any:
        import cv2
        import mss
        import numpy as np

        width, height = (int(image_size[0]), int(image_size[1]))
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid capture image_size: {image_size!r}")
        rect = self.get_window_rect()
        monitor = {
            "left": rect.left,
            "top": rect.top,
            "width": rect.width,
            "height": rect.height,
        }
        with mss.mss() as capture:
            bgra = np.asarray(capture.grab(monitor))
        bgr = bgra[..., :3]
        if bgr.shape[:2] != (height, width):
            bgr = cv2.resize(bgr, (width, height), interpolation=cv2.INTER_AREA)
        return bgr


class _PyWin32Api:
    """Small pywin32 adapter kept injectable for deterministic tests."""

    supported_keys = frozenset({"w", "a", "s", "d", "e", "space", "ctrl", "escape"})

    def __init__(self):
        try:
            import win32api
            import win32con
            import win32gui
            import win32process
        except ImportError as exc:
            raise RuntimeError(
                "Windows Portal control requires pywin32; install it with "
                "`python -m pip install pywin32`."
            ) from exc
        self.api = win32api
        self.con = win32con
        self.gui = win32gui
        self.process = win32process
        self._enable_dpi_awareness()
        self._vk = {
            "w": ord("W"),
            "a": ord("A"),
            "s": ord("S"),
            "d": ord("D"),
            "e": ord("E"),
            "space": win32con.VK_SPACE,
            "ctrl": win32con.VK_CONTROL,
            "escape": win32con.VK_ESCAPE,
        }
        self._mouse_flags = {
            1: (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP),
            2: (win32con.MOUSEEVENTF_MIDDLEDOWN, win32con.MOUSEEVENTF_MIDDLEUP),
            3: (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP),
        }

    @staticmethod
    def _enable_dpi_awareness() -> None:
        """Request physical-pixel coordinates before querying client geometry."""
        import ctypes

        try:
            # PER_MONITOR_AWARE_V2 is the pointer value -4.
            awareness = ctypes.c_void_p(-4 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(awareness):
                return
        except (AttributeError, OSError):
            pass
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            # Another library may already have fixed the process DPI mode.
            pass

    def find_windows(self, *, title: str | None, class_name: str | None) -> list[int]:
        matches: list[int] = []

        def visit(hwnd: int, _extra: Any) -> None:
            if not self.gui.IsWindowVisible(hwnd):
                return
            actual_title = self.gui.GetWindowText(hwnd)
            actual_class = self.gui.GetClassName(hwnd)
            if title is not None and actual_title != title:
                return
            if class_name is not None and actual_class != class_name:
                return
            matches.append(hwnd)

        self.gui.EnumWindows(visit, None)
        return matches

    def window_title(self, hwnd: int) -> str:
        return self.gui.GetWindowText(hwnd)

    def is_window(self, hwnd: int) -> bool:
        return bool(self.gui.IsWindow(hwnd))

    def foreground_window(self) -> int:
        return int(self.gui.GetForegroundWindow())

    def activate_window(self, hwnd: int) -> None:
        import time

        if self.gui.IsIconic(hwnd):
            self.gui.ShowWindow(hwnd, self.con.SW_RESTORE)
        self.gui.SetWindowPos(
            hwnd,
            self.con.HWND_TOP,
            0,
            0,
            0,
            0,
            self.con.SWP_NOMOVE
            | self.con.SWP_NOSIZE
            | self.con.SWP_SHOWWINDOW,
        )

        foreground = self.gui.GetForegroundWindow()
        current_thread = self.api.GetCurrentThreadId()
        target_thread = self.process.GetWindowThreadProcessId(hwnd)[0]
        foreground_thread = (
            self.process.GetWindowThreadProcessId(foreground)[0]
            if foreground
            else 0
        )
        attached: list[tuple[int, int]] = []
        try:
            for source_thread in {current_thread, foreground_thread}:
                if source_thread and source_thread != target_thread:
                    try:
                        self.process.AttachThreadInput(
                            source_thread, target_thread, True
                        )
                        attached.append((source_thread, target_thread))
                    except Exception:
                        pass

            # Pressing and releasing Alt temporarily relaxes Windows' foreground
            # lock without leaving a modifier held in the user's active app.
            self.api.keybd_event(self.con.VK_MENU, 0, 0, 0)
            self.api.keybd_event(
                self.con.VK_MENU, 0, self.con.KEYEVENTF_KEYUP, 0
            )
            self.gui.BringWindowToTop(hwnd)
            self.gui.SetForegroundWindow(hwnd)
            try:
                self.gui.SetFocus(hwnd)
            except Exception:
                pass
        finally:
            for source_thread, destination_thread in reversed(attached):
                try:
                    self.process.AttachThreadInput(
                        source_thread, destination_thread, False
                    )
                except Exception:
                    pass

        deadline = time.monotonic() + 1.0
        while self.gui.GetForegroundWindow() != hwnd and time.monotonic() < deadline:
            time.sleep(0.02)

    def client_rect_on_screen(self, hwnd: int) -> tuple[int, int, int, int]:
        left, top, right, bottom = self.gui.GetClientRect(hwnd)
        screen_left, screen_top = self.gui.ClientToScreen(hwnd, (left, top))
        return screen_left, screen_top, right - left, bottom - top

    def screen_width(self) -> int:
        return int(self.api.GetSystemMetrics(self.con.SM_CXSCREEN))

    def screen_height(self) -> int:
        return int(self.api.GetSystemMetrics(self.con.SM_CYSCREEN))

    def move_mouse_relative(self, du: int, dv: int) -> None:
        self.api.mouse_event(self.con.MOUSEEVENTF_MOVE, du, dv, 0, 0)

    def mouse_button(self, button: int, *, down: bool) -> None:
        down_flag, up_flag = self._mouse_flags[button]
        self.api.mouse_event(down_flag if down else up_flag, 0, 0, 0, 0)

    def keyboard_key(self, key: str, *, down: bool) -> None:
        vk = self._vk[key]
        scan_code = self.api.MapVirtualKey(vk, MAPVK_VK_TO_VSC)
        flags = self.con.KEYEVENTF_SCANCODE
        if not down:
            flags |= self.con.KEYEVENTF_KEYUP
        self.api.keybd_event(0, scan_code, flags, 0)


__all__ = [
    "DEFAULT_PORTAL_WINDOW_TITLE",
    "WindowsDesktopDisplaySession",
    "WindowsPortalBackend",
]
