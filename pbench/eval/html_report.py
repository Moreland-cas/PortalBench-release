from __future__ import annotations

"""Self-contained HTML visualization for offline and locally served reports."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from importlib.resources import files
import re
import socket
import subprocess
import threading
import time
from typing import Any
import webbrowser


def build_eval_html(payload: dict[str, Any]) -> str:
    """Embed packaged resources into a portable, self-contained report."""
    # Escape script delimiters in untrusted payloads before embedding JSON.
    payload_json = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    kind = {"suite": "Suite", "comparison": "Comparison"}.get(payload.get("_report", {}).get("kind"), "Eval")
    title = f"PBench {kind}: {payload.get('run_id', 'run')}"
    assets = files("pbench.eval").joinpath("static")
    html = assets.joinpath("report.html").read_text(encoding="utf-8")
    script = assets.joinpath("report.js").read_text(encoding="utf-8") + "\n" + assets.joinpath("comparison.js").read_text(encoding="utf-8")
    replacements = {
        "@@PBENCH_PAYLOAD@@": payload_json,
        "@@PBENCH_TITLE@@": _escape_html(title),
        "@@PBENCH_STYLE@@": assets.joinpath("report.css").read_text(encoding="utf-8"),
        "@@PBENCH_SCRIPT@@": script,
    }
    # One pass prevents user content that resembles a token from being expanded.
    return re.sub(r"@@PBENCH_(?:TITLE|STYLE|SCRIPT|PAYLOAD)@@", lambda m: replacements[m.group()], html)


def serve_html(
    html_text: str,
    *,
    host: str,
    port: int,
    open_browser: bool = False,
) -> None:
    """Serve HTML on a local HTTP server until interrupted."""

    html_bytes = html_text.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path not in ("/", "/index.html"):
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html_bytes)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    actual_port = _find_free_port(host, port)
    server = ThreadingHTTPServer((host, actual_port), Handler)
    browser_host = "127.0.0.1" if host in {"", "0.0.0.0"} else host
    url = f"http://{browser_host}:{actual_port}"
    print(f"[pbench.eval.html_report] serving {url}", flush=True)
    print("[pbench.eval.html_report] press Ctrl+C to stop", flush=True)
    if open_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[pbench.eval.html_report] stopped", flush=True)
    finally:
        server.server_close()


def _find_free_port(host: str, preferred_port: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, preferred_port))
        except OSError:
            sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _open_browser_later(url: str) -> None:
    time.sleep(0.25)
    if webbrowser.open(url, new=2):
        return
    try:
        subprocess.Popen(
            ["xdg-open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        print(f"[pbench.eval.html_report] open manually: {url}", flush=True)


def _escape_html(value: Any) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
