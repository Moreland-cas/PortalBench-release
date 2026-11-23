"""Local Generate/Execute panel for the real TimedInputExecutor.

Run with: python -m pbench.tools.low_level_control
Portal must already have a map loaded and netconsole enabled (-netconport 2000).
Opening the page or generating JSON does not connect to or move the game.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import random
import sys
import threading
import time
from urllib.parse import urlparse
import uuid

HERE = Path(__file__).resolve().parent

from pbench.control import InputSequence, TimedInputExecutor
from pbench.env.console import PortalConsole
from pbench.env.window import PortalWindowController


def generate_action(count=6, include_buttons=False, *, rng=None):
    if type(count) is not int or not 3 <= count <= 12:
        raise ValueError("Segment count must be an integer from 3 to 12")
    if type(include_buttons) is not bool:
        raise ValueError("include_buttons must be boolean")
    rng = rng or random.Random()
    segments = []
    for index in range(count):
        # The first two segments exercise continuous holding across a boundary.
        keys = ["w"] if index < 2 else list(rng.choice(
            [(), ("w",), ("a",), ("s",), ("d",), ("w", "space"), ("w", "ctrl")]
        ))
        segment = {"seconds": rng.choice([0.15, 0.25, 0.35, 0.5]), "keys": keys}
        if index == 1 or rng.random() < 0.4:
            segment["mouse_delta"] = [rng.choice([-80, -40, 40, 80]), rng.choice([-15, 0, 15])]
        if include_buttons and index == count - 2:
            segment["buttons"] = [rng.choice(["left", "right"])]
        segments.append(segment)
    segments[-1] = {"seconds": 0.3}
    InputSequence.from_value({"segments": segments})
    return {"name": "execute_input_sequence", "arguments": {"segments": segments}}


def parse_action(payload):
    if not isinstance(payload, dict) or set(payload) != {"name", "arguments"}:
        raise ValueError("Expected an action with name and arguments")
    if payload["name"] != "execute_input_sequence":
        raise ValueError("Only execute_input_sequence is supported")
    return InputSequence.from_value(payload["arguments"])


def foreground_window():
    if sys.platform == "win32":
        import win32gui
        return win32gui.GetForegroundWindow()
    return None


def restore_foreground(handle):
    if sys.platform == "win32" and handle:
        from pbench.env.platform.windows import _PyWin32Api
        api = _PyWin32Api()
        if api.is_window(handle):
            api.activate_window(handle)


class PanelState:
    def __init__(self, *, netconport=2000, window_title="PORTAL 2 - Direct3D 9",
                 output_dir=None,
                 console_factory=PortalConsole, window_factory=PortalWindowController):
        self.netconport = netconport
        self.window_title = window_title
        self.output_dir = Path(output_dir) if output_dir is not None else Path.cwd() / "data" / "run_data" / "low_level_control"
        self.console_factory = console_factory
        self.window_factory = window_factory
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.worker = None
        self.status = "idle"
        self.run_id = None
        self.result = None
        self.error = None
        self.warnings = []
        self.action = None
        self.image = None

    def snapshot(self):
        with self.lock:
            return {
                "status": self.status, "run_id": self.run_id,
                "busy": self.status in {"connecting", "running"},
                "result": self.result, "error": self.error,
                "warnings": list(self.warnings), "action": self.action,
                "image_url": f"/frame.png?run={self.run_id}" if self.image else None,
                "netconport": self.netconport, "window_title": self.window_title,
            }

    def execute(self, payload):
        sequence = parse_action(payload)  # Before any game connection or focus change.
        payload = json.loads(json.dumps(payload))
        with self.lock:
            if self.status in {"connecting", "running"}:
                raise RuntimeError("A sequence is already running")
            self.cancel.clear()
            self.status = "connecting"
            self.run_id = uuid.uuid4().hex
            self.result = self.error = self.image = None
            self.warnings = []
            self.action = payload
            self.worker = threading.Thread(target=self._run, args=(sequence,), daemon=True)
            self.worker.start()
        return self.snapshot()

    def stop(self):
        self.cancel.set()
        return self.snapshot()

    def _run(self, sequence):
        console = window = previous_window = None
        result = None
        error = None
        warnings = []
        image = None
        focused = False
        try:
            try:
                console = self.console_factory(host="127.0.0.1", port=self.netconport, dbg=False)
            except OSError as exc:
                raise RuntimeError(
                    f"Cannot connect to Portal 2 at 127.0.0.1:{self.netconport}. "
                    f"Start the game with -netconport {self.netconport} and load a map. ({exc})"
                ) from exc
            window = self.window_factory(window_title=self.window_title, dbg=False)
            console.command("gameui_hide; setpause", timeout=3.0)
            previous_window = foreground_window()
            window.activate_window()
            focused = True
            time.sleep(0.2)
            window.input.release_all()
            if self.cancel.is_set():
                raise RuntimeError("Stopped before execution")
            console.command("unpause", timeout=3.0)
            with self.lock:
                self.status = "running"
            low = TimedInputExecutor(window.input)

            def abort_reason():
                if self.cancel.is_set():
                    return "stopped by user"
                for event in console.poll_events():
                    if event.get("event_type") in {"player_death", "mapspawn_ready"}:
                        return str(event["event_type"])
                return None

            result = asdict(low.execute(sequence, remaining_seconds=sequence.requested_seconds + 0.5,
                                        should_abort=abort_reason))
        except Exception as exc:
            error = str(exc)
        finally:
            if window is not None:
                try:
                    window.input.release_all()
                except Exception as exc:
                    error = f"{error + '; ' if error else ''}Input cleanup failed: {exc}"
            if console is not None:
                try:
                    console.command("setpause", timeout=3.0)
                except Exception as exc:
                    error = f"{error + '; ' if error else ''}Pause failed: {exc}"
            if window is not None and focused:
                try:
                    import cv2
                    time.sleep(0.1)
                    rect = window.get_window_rect()
                    width = min(960, rect.width)
                    frame = window.capture_window_bgr((width, max(1, round(width * rect.height / rect.width))))
                    ok, encoded = cv2.imencode(".png", frame)
                    if not ok:
                        raise RuntimeError("PNG encoding failed")
                    image = encoded.tobytes()
                except Exception as exc:
                    warnings.append(f"Screenshot unavailable: {exc}")
                try:
                    restore_foreground(previous_window)
                except Exception as exc:
                    warnings.append(f"Could not restore browser focus: {exc}")
            if console is not None:
                try:
                    console.close()
                except Exception as exc:
                    warnings.append(f"Console cleanup: {exc}")
        status = "error" if error else ("completed" if result and result["ok"] else "aborted")
        try:
            run_dir = self.output_dir / self.run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "result.json").write_text(json.dumps({
                "action": self.action, "result": result, "error": error,
                "warnings": warnings, "status": status,
            }, indent=2), encoding="utf-8")
            if image:
                (run_dir / "frame.png").write_bytes(image)
        except OSError as exc:
            warnings.append(f"Could not save result: {exc}")
        with self.lock:
            self.result, self.error, self.warnings = result, error, warnings
            self.image, self.status = image, status

    def close(self):
        self.cancel.set()
        if self.worker is not None:
            self.worker.join()


def make_handler(state):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            if urlparse(self.path).path != "/api/state":
                super().log_message(format, *args)

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(HERE / "static"), **kwargs)

        def reply(self, value, status=200):
            body = json.dumps(value).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api/state":
                self.reply(state.snapshot())
            elif path == "/frame.png":
                with state.lock:
                    image = state.image
                if not image:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(image)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(image)
            else:
                super().do_GET()

        def do_POST(self):
            try:
                origin = self.headers.get("Origin")
                if origin and origin != f"http://{self.headers.get('Host')}":
                    self.reply({"error": "Origin is not allowed"}, 403)
                    return
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("Expected application/json")
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 262144:
                    raise ValueError("Invalid request size")
                payload = json.loads(self.rfile.read(length))
                path = urlparse(self.path).path
                if path == "/api/generate":
                    if not isinstance(payload, dict) or set(payload) - {"count", "include_buttons"}:
                        raise ValueError("Invalid generator options")
                    self.reply(generate_action(**payload))
                elif path == "/api/execute":
                    self.reply(state.execute(payload), 202)
                elif path == "/api/stop":
                    self.reply(state.stop())
                else:
                    self.reply({"error": "Unknown endpoint"}, 404)
            except (ValueError, TypeError) as exc:
                self.reply({"error": str(exc)}, 400)
            except RuntimeError as exc:
                self.reply({"error": str(exc)}, 409)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--netconport", type=int, default=2000)
    parser.add_argument("--window-title", default="PORTAL 2 - Direct3D 9")
    parser.add_argument("--output-dir", type=Path, default=None, help="Defaults to ./data/run_data/low_level_control.")
    args = parser.parse_args()
    if sys.platform == "win32":
        from pbench.env.platform.windows import _PyWin32Api
        if not _PyWin32Api().find_windows(title=None, class_name=None):
            parser.error(
                "No visible Windows desktop is accessible. Start this server "
                "from PowerShell on your interactive desktop, outside the agent "
                "sandbox. A sandboxed service cannot find or control the game window."
            )
    state = PanelState(netconport=args.netconport, window_title=args.window_title, output_dir=args.output_dir)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    print(f"Low-level control panel: http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.close()


if __name__ == "__main__":
    main()
