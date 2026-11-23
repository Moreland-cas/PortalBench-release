"""Interactive smoke test for an already-running Windows Portal 2 game.

This deliberately lives outside the normal pytest suite because it injects
real keyboard/mouse input and requires a human to judge the game response.
Run it directly with ``python tests/manual/test_windows_low_level_backend.py``.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time


# Direct script execution puts tests/manual, not the repository root, first on
# sys.path. Prefer this checkout over any editable install of another worktree.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Visually verify Windows Portal 2 capture and input. Start the game, "
            "load a safe chamber, and leave the game window visible first."
        )
    )
    parser.add_argument(
        "--window-title",
        default="PORTAL 2 - Direct3D 9",
        help="exact Portal 2 window title",
    )
    parser.add_argument(
        "--capture",
        type=Path,
        default=Path("portal2_windows_smoke.png"),
        help="path for the captured test frame",
    )
    parser.add_argument(
        "--no-clicks",
        action="store_true",
        help="skip left/right portal-gun clicks",
    )
    parser.add_argument(
        "--netconport",
        type=int,
        default=2000,
        help=(
            "Portal 2 netconsole port used to issue a deterministic unpause "
            "before injecting input"
        ),
    )
    args = parser.parse_args()

    if sys.platform != "win32":
        parser.error("this smoke test must run on Windows")

    import cv2

    from pbench.env.window import PortalWindowController
    from pbench.env.console import PortalConsole

    controller = PortalWindowController(
        display_id=0,
        window_title=args.window_title,
        dbg=True,
    )

    print(
        "Found the Portal 2 window. Verifying netconsole, hiding GameUI, "
        "and forcing unpause."
    )
    console = PortalConsole(port=args.netconport, dbg=True)
    try:
        console.send("gameui_hide")
        console.send("unpause")
        time.sleep(0.2)
        readiness_token = "PBENCH_WINDOWS_SMOKE_READY"
        response = console.command(f"echo {readiness_token}", timeout=3.0)
        if readiness_token not in response:
            raise RuntimeError(
                "Portal netconsole did not acknowledge the readiness check; "
                "no keyboard or mouse input was injected"
            )
    except Exception:
        console.close()
        raise

    print(
        "Portal 2 acknowledged netconsole; GameUI hide and unpause were sent."
    )
    print("The test will focus it in 3 seconds.")
    print("Expected visual sequence: short forward move, then view right and left.")
    if not args.no_clicks:
        print("It will also fire the blue and orange portal gun once each.")
    time.sleep(3)

    try:
        controller.activate_window()
        time.sleep(0.5)

        rect = controller.get_window_rect()
        frame = controller.capture_window_bgr((rect.width, rect.height))
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(args.capture), frame):
            raise RuntimeError(f"failed to save capture to {args.capture}")

        controller.activate_window()
        controller.start_moving_w()
        time.sleep(0.6)
        controller.end_moving_w()
        time.sleep(0.3)

        controller.activate_window()
        controller.move_mouse(220, 0)
        time.sleep(0.5)
        controller.activate_window()
        controller.move_mouse(-440, 0)
        time.sleep(0.5)
        controller.activate_window()
        controller.move_mouse(220, 0)
        time.sleep(0.3)

        if not args.no_clicks:
            controller.activate_window()
            controller.shoot_left()
            time.sleep(0.5)
            controller.activate_window()
            controller.shoot_right()
            time.sleep(0.5)
    finally:
        controller.release_all()
        console.close()

    print(f"Smoke test complete. Captured frame: {args.capture.resolve()}")
    print("Judge movement, view rotation, clicks, and screenshot visually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
