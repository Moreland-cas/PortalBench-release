"""Local HTTP adapter for the read-only trajectory explorer."""
from __future__ import annotations

import argparse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import threading
from urllib.parse import parse_qs, urlsplit
import webbrowser

from .index import RunIndex, default_data_root, signature
from .trajectory import load_trajectory, render_image


class ExplorerState:
    def __init__(self, data_root, *, include_abnormal=False):
        self.index = RunIndex(Path(data_root), include_abnormal=include_abnormal)
        self.lock = threading.RLock()
        self.cache = OrderedDict()
        self.image_cache = OrderedDict()
        self.index.refresh()

    def trajectory(self, key):
        with self.lock:
            directory = self.index.paths[key]
            stamp = [signature(directory / f) for f in ("decisions.jsonl", "events.json", "manifest.json")]
            entry = self.cache.get(key)
            if entry is None or entry[0] != stamp:
                entry = (stamp, load_trajectory(directory, self.index.row(key)))
                self.cache[key] = entry
            self.cache.move_to_end(key)
            while len(self.cache) > 3:
                self.cache.popitem(last=False)
            return entry[1]

    def image(self, key, index, mode, historical):
        with self.lock:
            trajectory = self.trajectory(key)
            if index < 0 or index >= len(trajectory["frames"]):
                raise KeyError("Unknown frame")
            stamp = tuple(signature(self.index.paths[key] / "decisions.jsonl") or [])
            cache_key = key, index, mode, historical, stamp
            if cache_key not in self.image_cache:
                self.image_cache[cache_key] = render_image(self.index.paths[key], trajectory, index, mode, historical)
            self.image_cache.move_to_end(cache_key)
            while len(self.image_cache) > 48:
                self.image_cache.popitem(last=False)
            return self.image_cache[cache_key]


def make_handler(state):
    static = Path(__file__).parent / "static"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            if args and str(args[1] if len(args) > 1 else "") not in {"200", "304"}:
                super().log_message(format, *args)

        def send_data(self, data, mime, status=200, cache=False):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=60" if cache else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def send_json(self, data, status=200):
            self.send_data(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def do_GET(self):
            url = urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            params = parse_qs(url.query)
            try:
                if url.path == "/api/index":
                    with state.lock:
                        self.send_json(state.index.payload())
                elif len(parts) == 3 and parts[:2] == ["api", "run"]:
                    self.send_json(state.trajectory(parts[2]))
                elif len(parts) == 4 and parts[:2] == ["api", "image"]:
                    mode = params.get("mode", ["raw"])[0]
                    if mode not in {"raw", "model", "overlay"}:
                        raise ValueError("Unknown image mode")
                    data, mime = state.image(parts[2], int(parts[3]), mode, params.get("historical") == ["1"])
                    self.send_data(data, mime, cache=True)
                elif len(parts) == 3 and parts[:2] == ["api", "thumbnail"]:
                    path = state.index.thumbnails[parts[2]]
                    self.send_data(path.read_bytes(), mimetypes.guess_type(path.name)[0] or "image/jpeg", cache=True)
                elif url.path in {"/", "/app.js", "/style.css"}:
                    path = static / ("index.html" if url.path == "/" else url.path[1:])
                    self.send_data(path.read_bytes(), (mimetypes.guess_type(path.name)[0] or "text/plain") + "; charset=utf-8")
                else:
                    self.send_json({"error": "Not found"}, 404)
            except (KeyError, StopIteration, IndexError, FileNotFoundError) as exc:
                self.send_json({"error": str(exc)}, 404)
            except (ValueError, TypeError) as exc:
                self.send_json({"error": str(exc)}, 400)
            except Exception as exc:
                self.log_error("%s", exc)
                self.send_json({"error": f"Unable to read archived data: {exc}"}, 500)

        def do_POST(self):
            if self.path != "/api/refresh":
                self.send_json({"error": "This viewer is read-only"}, 405)
                return
            with state.lock:
                state.cache.clear()
                state.image_cache.clear()
                self.send_json(state.index.refresh())

    return Handler


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=default_data_root(), help="Default: data/ in the source checkout")
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser automatically")
    parser.add_argument("--include-abnormal", action="store_true", help="Also index interrupted, errored, and unfinished attempts")
    return parser


def main():
    args = build_parser().parse_args()
    print(f"Indexing archived runs in {args.data_root} ...", flush=True)
    state = ExplorerState(args.data_root, include_abnormal=args.include_abnormal)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Trajectory Explorer: {url} ({len(state.index.rows)} runs)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
