"""Manual live check of the full Windows PortalRuntime attach lifecycle.

This test attaches, verifies netconsole, captures one frame, and closes. It
does not inject movement or mouse-button input.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace
import sys


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="Test Windows PortalRuntime attach")
    parser.add_argument("--netconport", type=int, default=2000)
    parser.add_argument(
        "--window-title",
        default="PORTAL 2 - Direct3D 9",
    )
    parser.add_argument(
        "--capture",
        type=Path,
        default=Path("portal2_windows_env_smoke.png"),
    )
    parser.add_argument("--connect-timeout", type=float, default=10.0)
    args = parser.parse_args()

    if sys.platform != "win32":
        parser.error("this smoke test must run on Windows")

    import cv2

    from pbench.env.runtime import PortalRuntime

    cfg = SimpleNamespace(
        launch_game=False,
        display_backend="windows",
        window_title=args.window_title,
        portal_netconport=args.netconport,
        console_connect_timeout=args.connect_timeout,
        console_retry_interval=0.5,
        use_speedhack=False,
        enable_vnc_server=False,
        dbg=True,
    )

    env = PortalRuntime(cfg)
    try:
        token = "PBENCH_WINDOWS_ENV_READY"
        response = env._pconsole.command(f"echo {token}", timeout=3.0)
        if token not in response:
            raise RuntimeError("PortalRuntime netconsole readiness check failed")

        frame = env.capture_rgb()
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(args.capture), frame):
            raise RuntimeError(f"failed to save capture to {args.capture}")
        print(
            "PortalRuntime attach OK: "
            f"display={env.display_str}, frame={frame.shape}, "
            f"capture={args.capture.resolve()}"
        )
    finally:
        env.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
