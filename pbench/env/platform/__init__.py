"""Platform-specific Portal runtime backends."""

from pbench.env.platform.base import (
    CaptureBackend,
    DisplaySession,
    InputBackend,
    PortalPlatformBackend,
    WindowBackend,
    WindowRect,
)
from pbench.env.platform.windows import (
    DEFAULT_PORTAL_WINDOW_TITLE,
    WindowsDesktopDisplaySession,
    WindowsPortalBackend,
)
from pbench.env.platform.x11 import (
    LinuxDesktopDisplaySession,
    X11PortalBackend,
    XvfbDisplaySession,
)

__all__ = [
    "CaptureBackend",
    "DisplaySession",
    "InputBackend",
    "PortalPlatformBackend",
    "WindowBackend",
    "WindowRect",
    "DEFAULT_PORTAL_WINDOW_TITLE",
    "LinuxDesktopDisplaySession",
    "WindowsDesktopDisplaySession",
    "WindowsPortalBackend",
    "X11PortalBackend",
    "XvfbDisplaySession",
]
