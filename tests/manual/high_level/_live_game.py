"""Shared connection and CLI helpers for manual high-level live tests."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Iterator


REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


_CONSOLE_MARKER = "::PORTAL_CONSOLE::"
_NOISY_CONSOLE_PATTERNS = (
    "PBench.PlayerView.Ensure()",
    "PBench.PlayerView.IsReady()",
    "PBench.ApiControl.PoseJson()",
    "script_execute ",
    'IncludeScript("pbench/device/portal")',
)


def _web_console_log(message: str) -> None:
    if os.environ.get("PBENCH_WEB_LOG_CHANNEL") == "1":
        print(f"{_CONSOLE_MARKER}{message}", flush=True)


def _is_noisy_console_command(command: str) -> bool:
    return any(pattern in command for pattern in _NOISY_CONSOLE_PATTERNS)


class _VisiblePortalConsole:
    """Proxy that emits useful netconsole activity to the web console pane."""

    def __init__(self, console):
        self._console = console

    def command(self, command: str, timeout: float = 5.0) -> str:
        noisy = _is_noisy_console_command(command)
        if not noisy:
            _web_console_log(f"> {command}")
        output = self._console.command(command, timeout=timeout)
        cleaned = output.strip()
        if not noisy and cleaned:
            _web_console_log(cleaned)
        return output

    def send(self, command: str) -> None:
        if not _is_noisy_console_command(command):
            _web_console_log(f"> {command}")
        self._console.send(command)

    def __getattr__(self, name: str):
        return getattr(self._console, name)


def add_connection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--netconport", type=int, default=2000)
    parser.add_argument("--display", type=int, default=0)
    parser.add_argument(
        "--window-title",
        default="PORTAL 2 - Direct3D 9" if sys.platform == "win32" else "PORTAL 2 - Vulkan",
    )
    parser.add_argument(
        "--no-prepare",
        action="store_true",
        help="do not send gameui_hide and unpause before the test",
    )


def point3(values: list[str]) -> tuple[float, float, float]:
    if len(values) != 3:
        raise argparse.ArgumentTypeError("a world point needs exactly X Y Z")
    return tuple(float(value) for value in values)  # type: ignore[return-value]


def entity_identity(args: argparse.Namespace) -> dict[str, object]:
    if not args.targetname and args.entity_index is None:
        raise ValueError("provide --targetname or --entity-index")
    return {
        "targetname": args.targetname or None,
        "entity_index": args.entity_index,
    }


def add_entity_arguments(parser: argparse.ArgumentParser, noun: str) -> None:
    parser.add_argument("--targetname", help=f"targetname of the {noun}")
    parser.add_argument(
        "--entity-index", type=int, help=f"entity index of the {noun}"
    )


def print_result(result: object) -> None:
    if hasattr(result, "raw"):
        print(json.dumps(getattr(result, "raw"), indent=2, sort_keys=True))
        return
    ok = getattr(result, "ok", None)
    reason = getattr(result, "reason", None)
    if ok is not None:
        print(f"result: ok={ok}, reason={reason!r}")
        if not ok:
            raise RuntimeError(str(reason))
        return
    print(result)


def _shortest_angle_delta(after: float, before: float) -> float:
    return (after - before + 180.0) % 360.0 - 180.0


def print_pose_delta(before, after) -> None:
    """Print position/view changes in the player's initial local frame."""
    raw = before.raw
    try:
        forward = tuple(float(value) for value in raw["forward"])
        right = tuple(float(value) for value in raw["right"])
        up = tuple(float(value) for value in raw["up"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("initial pose has no valid local basis") from exc

    world_delta = tuple(
        float(after.origin[index]) - float(before.origin[index])
        for index in range(3)
    )

    def project(axis) -> float:
        return sum(world_delta[index] * axis[index] for index in range(3))

    angle_delta = tuple(
        _shortest_angle_delta(after.eye_angles[index], before.eye_angles[index])
        for index in range(3)
    )
    payload = {
        "before": {
            "origin": list(before.origin),
            "eye_angles_pitch_yaw_roll": list(before.eye_angles),
        },
        "after": {
            "origin": list(after.origin),
            "eye_angles_pitch_yaw_roll": list(after.eye_angles),
        },
        "delta_in_initial_agent_frame": {
            "forward": project(forward),
            "right": project(right),
            "up": project(up),
            "distance": math.sqrt(sum(value * value for value in world_delta)),
            "pitch_degrees": angle_delta[0],
            "yaw_degrees": angle_delta[1],
            "roll_degrees": angle_delta[2],
        },
    }
    print("pose before/after and delta in initial agent frame:")
    print(json.dumps(payload, indent=2, sort_keys=True), flush=True)


@contextmanager
def live_controller(args: argparse.Namespace) -> Iterator[object]:
    from pbench.control import GameController
    from pbench.control.grounded_control import GroundedController
    from pbench.env.console import PortalConsole
    from pbench.env.window import PortalWindowController

    raw_console = PortalConsole(host=args.host, port=args.netconport, dbg=True)
    console = _VisiblePortalConsole(raw_console)
    pcontrol = None
    controller = None
    previous_foreground = None
    if sys.platform == "win32":
        try:
            import win32gui

            previous_foreground = win32gui.GetForegroundWindow()
        except Exception:
            pass
    try:
        if not args.no_prepare:
            console.send("gameui_hide")
            console.send("unpause")
            token = "PBENCH_HIGH_LEVEL_LIVE_READY"
            response = console.command(f"echo {token}", timeout=3.0)
            if token not in response:
                raise RuntimeError("Portal netconsole readiness check failed")

        pcontrol = PortalWindowController(
            display_id=args.display,
            window_title=args.window_title,
            dbg=False,
        )
        pcontrol.activate_window()
        time.sleep(0.3)
        controller = GroundedController(GameController(pcontrol, console))
        print(
            "connected to current game: "
            f"window={args.window_title!r}, netcon={args.host}:{args.netconport}"
        )
        yield controller
    finally:
        if controller is not None:
            try:
                controller.uncrouch()
            except Exception:
                pass
        if pcontrol is not None:
            try:
                pcontrol.release_all()
            except Exception:
                pass
        try:
            console.send("setpause")
            time.sleep(0.1)
            print("cleanup: game paused with setpause and input released", flush=True)
        except Exception:
            pass
        raw_console.close()
        if sys.platform == "win32" and previous_foreground:
            try:
                from pbench.env.platform.windows import _PyWin32Api

                if _PyWin32Api().is_window(previous_foreground):
                    _PyWin32Api().activate_window(previous_foreground)
            except Exception:
                pass


def parser(description: str) -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=description)
    add_connection_arguments(result)
    return result
