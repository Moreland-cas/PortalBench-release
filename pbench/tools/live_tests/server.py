"""Local web panel for running whitelisted PortalBench manual live tests."""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser


WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path.cwd()
MANUAL_DIR = REPO_ROOT / "tests" / "manual"

from pbench.tools.live_tests.scenario_registry import TESTS


def _coerce(value: Any, spec: dict[str, Any]) -> str | None:
    if value in (None, "") and spec.get("optional"):
        return None
    kind = spec["type"]
    if kind == "choice":
        text = str(value)
        if text not in spec["choices"]:
            raise ValueError(f"{spec['name']} must be one of {spec['choices']}")
        return text
    if kind == "int":
        return str(int(value))
    if kind == "float":
        number = float(value)
        if not (-1e12 < number < 1e12):
            raise ValueError(f"{spec['name']} is outside the allowed range")
        return f"{number:g}"
    if kind == "str":
        text = str(value)
        if len(text) > 256 or "\x00" in text:
            raise ValueError(f"invalid {spec['name']}")
        return text
    raise ValueError(f"unsupported parameter type {kind!r}")


def build_command(
    test_id: str,
    params: dict[str, Any],
    *,
    host: str,
    netconport: int,
    window_title: str,
) -> list[str]:
    spec = TESTS.get(test_id)
    if spec is None:
        raise ValueError(f"unknown test id {test_id!r}")
    script = (MANUAL_DIR / spec["script"]).resolve()
    if MANUAL_DIR.resolve() not in script.parents or not script.is_file():
        raise ValueError("registered test script is unavailable")

    command = [sys.executable, "-u", str(script)]
    for item in spec["params"]:
        raw = params.get(item["name"], item.get("default"))
        value = _coerce(raw, item)
        if value is None:
            continue
        flag = item.get("flag")
        if flag:
            command.extend([flag, value])
        else:
            command.append(value)
    command.extend([
        "--host", host,
        "--netconport", str(netconport),
        "--window-title", window_title,
    ])
    return command


@dataclass
class RunState:
    lock: threading.RLock = field(default_factory=threading.RLock)
    process: subprocess.Popen[str] | None = None
    reader: threading.Thread | None = None
    test_id: str | None = None
    label: str | None = None
    command: list[str] | None = None
    started_at: float | None = None
    finished_at: float | None = None
    exit_code: int | None = None
    status: str = "idle"
    visual_result: str | None = None
    previous_foreground: int | None = None
    artifact: dict[str, Any] | None = None
    logs: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=5000))
    next_log_id: int = 1

    def log(self, source: str, message: str) -> None:
        with self.lock:
            self.logs.append({
                "id": self.next_log_id,
                "time": time.strftime("%H:%M:%S"),
                "source": source,
                "message": message.rstrip("\r\n"),
            })
            self.next_log_id += 1


STATE = RunState()
CONSOLE_MARKER = "::PORTAL_CONSOLE::"
ARTIFACT_MARKER = "::WEB_ARTIFACT::"
ARTIFACTS = {
    "visible_entity_boxes": REPO_ROOT / "portal2_visible_entity_boxes.png",
}


def _foreground_window() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import win32gui

        return int(win32gui.GetForegroundWindow())
    except Exception:
        return None


def _emergency_cleanup(host: str, port: int, restore_hwnd: int | None) -> None:
    """Pause Portal and release supported inputs even after forced termination."""
    STATE.log("CLEANUP", "releasing keyboard/mouse input and pausing Portal 2")
    try:
        from pbench.env.console import PortalConsole

        console = PortalConsole(host=host, port=port, dbg=False)
        try:
            console.send("setpause")
            time.sleep(0.1)
        finally:
            console.close()
    except Exception as exc:
        STATE.log("CLEANUP", f"netconsole pause failed: {exc}")

    if sys.platform == "win32":
        try:
            import win32api
            import win32con
            import win32gui

            for vk in (
                ord("W"), ord("A"), ord("S"), ord("D"), ord("E"),
                win32con.VK_SPACE, win32con.VK_CONTROL,
            ):
                scan = win32api.MapVirtualKey(vk, 0)
                win32api.keybd_event(
                    0, scan, win32con.KEYEVENTF_SCANCODE | win32con.KEYEVENTF_KEYUP, 0
                )
            for flag in (
                win32con.MOUSEEVENTF_LEFTUP,
                win32con.MOUSEEVENTF_RIGHTUP,
                win32con.MOUSEEVENTF_MIDDLEUP,
            ):
                win32api.mouse_event(flag, 0, 0, 0, 0)
            if restore_hwnd and win32gui.IsWindow(restore_hwnd):
                from pbench.env.platform.windows import _PyWin32Api

                _PyWin32Api().activate_window(restore_hwnd)
        except Exception as exc:
            STATE.log("CLEANUP", f"Win32 cleanup/focus restore failed: {exc}")
    STATE.log("CLEANUP", "cleanup complete; control returned to the user")


def _log_process_line(line: str) -> None:
    if line.startswith(ARTIFACT_MARKER):
        artifact_id = line[len(ARTIFACT_MARKER):].strip()
        path = ARTIFACTS.get(artifact_id)
        if path is not None and path.is_file():
            stat = path.stat()
            with STATE.lock:
                STATE.artifact = {
                    "id": artifact_id,
                    "url": f"/api/artifact/{artifact_id}?v={stat.st_mtime_ns}",
                    "updated_at": stat.st_mtime,
                }
            STATE.log("PYTHON", f"image preview ready: {path.name}")
        return
    if line.startswith(CONSOLE_MARKER):
        message = line[len(CONSOLE_MARKER):].strip()
        if message:
            STATE.log("CONSOLE", message)
        return
    if line.strip():
        STATE.log("PYTHON", line)


def _finish_run(process: subprocess.Popen[str], host: str, port: int) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        _log_process_line(line)
    exit_code = process.wait()
    with STATE.lock:
        restore_hwnd = STATE.previous_foreground
    _emergency_cleanup(host, port, restore_hwnd)
    with STATE.lock:
        STATE.exit_code = exit_code
        STATE.finished_at = time.time()
        STATE.status = "passed" if exit_code == 0 else "failed"
        STATE.process = None
    STATE.log("RESULT", f"process exited with code {exit_code}")


def start_run(payload: dict[str, Any]) -> None:
    test_id = str(payload.get("test_id", ""))
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    host = str(payload.get("host", "127.0.0.1"))
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("only the local Portal netconsole is allowed")
    port = int(payload.get("netconport", 2000))
    if not 1 <= port <= 65535:
        raise ValueError("invalid netconsole port")
    window_title = str(payload.get("window_title", "PORTAL 2 - Direct3D 9"))
    command = build_command(
        test_id, params, host=host, netconport=port, window_title=window_title
    )

    with STATE.lock:
        if STATE.process is not None and STATE.process.poll() is None:
            raise RuntimeError("another live test is already running")
        STATE.test_id = test_id
        STATE.label = TESTS[test_id]["label"]
        STATE.command = command
        STATE.started_at = time.time()
        STATE.finished_at = None
        STATE.exit_code = None
        STATE.status = "running"
        STATE.visual_result = None
        STATE.artifact = None
        STATE.previous_foreground = _foreground_window()
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PBENCH_WEB_LOG_CHANNEL"] = "1"
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        STATE.process = subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        process = STATE.process
        STATE.reader = threading.Thread(
            target=_finish_run,
            args=(process, host, port),
            name=f"PortalLiveTest:{test_id}",
            daemon=True,
        )
        STATE.reader.start()
    STATE.log("SERVER", f"started {TESTS[test_id]['label']}")
    STATE.log("COMMAND", subprocess.list2cmdline(command))


def stop_run() -> None:
    with STATE.lock:
        process = STATE.process
        if process is None or process.poll() is not None:
            return
        STATE.status = "stopping"
    STATE.log("SERVER", "stop requested")
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()


def portal_status(host: str, port: int, title: str) -> dict[str, Any]:
    console_ok = False
    try:
        with socket.create_connection((host, port), timeout=0.2):
            console_ok = True
    except OSError:
        pass
    window_ok = False
    if sys.platform == "win32":
        try:
            import win32gui

            def visit(hwnd: int, _extra: Any) -> None:
                nonlocal window_ok
                if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == title:
                    window_ok = True

            win32gui.EnumWindows(visit, None)
        except Exception:
            pass
    return {"console": console_ok, "window": window_ok}


def capture_current_game_png(
    title: str,
    *,
    host: str = "127.0.0.1",
    port: int = 2000,
    width: int = 960,
    height: int = 540,
) -> bytes:
    """Hide GameUI, pause Portal, then capture without injecting input."""
    if not title or len(title) > 256 or "\x00" in title:
        raise ValueError("invalid window title")
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("only the local Portal netconsole is allowed")
    if not 1 <= port <= 65535:
        raise ValueError("invalid netconsole port")
    if not 1 <= width <= 3840 or not 1 <= height <= 2160:
        raise ValueError("invalid capture size")

    import cv2
    from pbench.env.console import PortalConsole
    from pbench.env.window import PortalWindowController

    console = PortalConsole(host=host, port=port, dbg=False)
    try:
        console.send("gameui_hide")
        console.send("setpause")
        token = "PBENCH_WEB_CAPTURE_READY"
        response = console.command(f"echo {token}", timeout=3.0)
        if token not in response:
            raise RuntimeError("Portal did not confirm screenshot preparation")
    finally:
        console.close()
    time.sleep(0.1)

    controller = PortalWindowController(window_title=title, dbg=False)
    frame = controller.capture_window_bgr((width, height))
    ok, encoded = cv2.imencode(".png", frame)
    if not ok:
        raise RuntimeError("failed to encode current game image")
    return encoded.tobytes()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(WEB_DIR / "static"), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        # Browser polling and static-resource requests are intentionally silent.
        pass

    def _json(self, payload: Any, status: int = 200) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 100_000:
            raise ValueError("request body is too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/tests":
            self._json(TESTS)
            return
        if parsed.path == "/api/state":
            query = parse_qs(parsed.query)
            since = int(query.get("since", ["0"])[0])
            with STATE.lock:
                logs = [item for item in STATE.logs if item["id"] > since]
                payload = {
                    "status": STATE.status,
                    "test_id": STATE.test_id,
                    "label": STATE.label,
                    "command": STATE.command,
                    "started_at": STATE.started_at,
                    "finished_at": STATE.finished_at,
                    "exit_code": STATE.exit_code,
                    "visual_result": STATE.visual_result,
                    "artifact": STATE.artifact,
                    "logs": logs,
                }
            self._json(payload)
            return
        if parsed.path == "/api/portal-status":
            query = parse_qs(parsed.query)
            host = query.get("host", ["127.0.0.1"])[0]
            port = int(query.get("port", ["2000"])[0])
            title = query.get("title", ["PORTAL 2 - Direct3D 9"])[0]
            self._json(portal_status(host, port, title))
            return
        if parsed.path == "/api/current-game-image":
            query = parse_qs(parsed.query)
            title = query.get("title", ["PORTAL 2 - Direct3D 9"])[0]
            host = query.get("host", ["127.0.0.1"])[0]
            port = int(query.get("port", ["2000"])[0])
            try:
                payload = capture_current_game_png(title, host=host, port=port)
            except (ValueError, RuntimeError) as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path.startswith("/api/artifact/"):
            artifact_id = parsed.path.removeprefix("/api/artifact/")
            path = ARTIFACTS.get(artifact_id)
            if path is None or not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            payload = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return
        super().do_GET()

    def do_POST(self) -> None:
        try:
            if self.path == "/api/run":
                start_run(self._body())
                self._json({"ok": True}, HTTPStatus.ACCEPTED)
                return
            if self.path == "/api/stop":
                stop_run()
                self._json({"ok": True})
                return
            if self.path == "/api/clear":
                with STATE.lock:
                    STATE.logs.clear()
                self._json({"ok": True})
                return
            if self.path == "/api/visual-result":
                result = str(self._body().get("result", ""))
                if result not in {"passed", "failed", "unclear"}:
                    raise ValueError("invalid visual result")
                with STATE.lock:
                    STATE.visual_result = result
                STATE.log("VISUAL", f"human result: {result}")
                self._json({"ok": True})
                return
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, RuntimeError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


def main() -> int:
    global MANUAL_DIR, REPO_ROOT
    cli = argparse.ArgumentParser(description="PortalBench local live-test web panel")
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--no-browser", action="store_true")
    cli.add_argument("--manual-dir", type=Path, default=None, help="Manual scenario directory; defaults to ./tests/manual (requires a development checkout).")
    args = cli.parse_args()
    if args.manual_dir is not None:
        MANUAL_DIR = args.manual_dir.expanduser().resolve()
        REPO_ROOT = MANUAL_DIR.parent.parent
        ARTIFACTS["visible_entity_boxes"] = REPO_ROOT / "portal2_visible_entity_boxes.png"
    if not MANUAL_DIR.is_dir():
        cli.error("manual scenarios not found; pass --manual-dir pointing to a development checkout")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"PortalBench live-test panel: {url}")
    print("Press Ctrl+C to stop. The server only listens on 127.0.0.1.")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_run()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
