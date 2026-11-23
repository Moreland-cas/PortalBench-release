"""Local Human-API / native-control panel for PortalBench.

Two orthogonal CLI choices produce four useful modes:

* ``--control api`` or ``--control native`` selects the control interface.
* Omitting or providing ``--map-yaml`` selects free-play or benchmark mode.

The server always binds to localhost. Human-API actions use the exact validated
catalog and executor used by the VLM baseline.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse
import uuid
import webbrowser

import yaml


HERE = Path(__file__).resolve().parent

from pbench.control.actions import (
    get_action_catalog,
    ActionDispatch,
)
from pbench.io import to_jsonable, write_jsonl
from pbench.paths import relative_reference
from pbench.env.benchmark.boundary import make_object_id
from pbench.control import (
    InstanceProjectionResult,
    GameController,
    ProjectedInstance,
)
from pbench.control import EGOCENTRIC_ACTION_SPECS
from pbench.control.grounded_control import GROUNDED_ACTION_SPECS
from pbench.env.console import PortalConsole
from pbench.env.window import PortalWindowController
from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
from pbench.env.benchmark.record import BenchmarkRecord


_HUMAN_ENTITY_SELECTION_ACTIONS = frozenset({
    "aim_at_entity",
    "approach_and_pick_up",
    "step_on_floor_button",
    "approach_and_press_button",
    "place_cube_on_button",
})


def _now_name() -> str:
    return time.strftime("%Y-%m-%d-%H-%M-%S", time.localtime())


def _map_info(path: Path) -> tuple[str, str]:
    with path.open("r", encoding="utf-8") as stream:
        raw = yaml.safe_load(stream)
    if not isinstance(raw, dict):
        raise TypeError(f"map YAML root must be a mapping: {path}")
    map_id = raw.get("map_id")
    if not isinstance(map_id, str) or not map_id.strip():
        raise ValueError(f"map YAML must define map_id: {path}")
    source = raw.get("source_map_id") or f"pbench/{map_id.strip('/')}"
    if not isinstance(source, str) or not source.strip():
        raise ValueError(f"invalid source_map_id: {path}")
    return map_id.strip("/"), source.strip("/")


def _action_catalog() -> list[dict[str, Any]]:
    descriptions = {item["name"]: item for item in get_action_catalog(include_grounded=True)}
    catalog = []
    for spec in (*EGOCENTRIC_ACTION_SPECS, *GROUNDED_ACTION_SPECS):
        arguments = [
            {
                "name": argument.name,
                "description": argument.description,
                "required": (
                    False
                    if spec.name in _HUMAN_ENTITY_SELECTION_ACTIONS
                    and argument.name == "obj_frame_id"
                    else argument.required
                ),
            }
            for argument in spec.arguments
        ]
        if spec.name in _HUMAN_ENTITY_SELECTION_ACTIONS:
            arguments.append({
                "name": "entity_info",
                "description": (
                    "optional identity entered through separate targetname and "
                    "entity_index fields; use exactly one of entity_info or "
                    "obj_frame_id"
                ),
                "required": False,
            })
        catalog.append({
            **descriptions[spec.name],
            "arguments": arguments,
        })
    return catalog


@dataclass
class HumanControlState:
    control: str
    map_yaml: Path | None
    host: str
    netconport: int
    window_title: str
    output_dir: Path
    map_id_override: str | None = None
    map_load_wait_s: float = 3.0
    focus_wait_s: float = 0.3
    pause_settle_wait_s: float = 0.1
    lock: threading.RLock = field(default_factory=threading.RLock)
    console: PortalConsole | None = None
    pcontrol: PortalWindowController | None = None
    controller: GameController | None = None
    executor: ActionDispatch | None = None
    session: BenchmarkRecord | None = None
    lifecycle: BenchmarkLifecycle | None = None
    run_dir: Path | None = None
    log_fp: Any = None
    history: list[dict[str, Any]] = field(default_factory=list)
    env_step: int = 0
    completed: bool = False
    stopped: bool = False
    completion_source: str | None = None
    last_error: str | None = None
    event_thread: threading.Thread | None = None
    instance_overlay_png: bytes | None = None
    instance_overlay_version: int = 0
    vscript_output: list[str] = field(default_factory=list)
    python_output: list[str] = field(default_factory=list)

    @property
    def benchmark(self) -> bool:
        return self.map_yaml is not None

    @property
    def mode(self) -> str:
        return "benchmark" if self.benchmark else "free"

    def start(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        run_name = f"human-{self.control}-{self.mode}-{_now_name()}-{uuid.uuid4().hex[:8]}"
        self.run_dir = self.output_dir / run_name
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.log_fp = (self.run_dir / "decisions.jsonl").open(
            "w", encoding="utf-8", buffering=1
        )

        self.console = PortalConsole(
            host=self.host,
            port=self.netconport,
            dbg=False,
        )

        if self.benchmark:
            map_id, source_map_id = _map_info(self.map_yaml)
            if self.map_id_override:
                source_map_id = self.map_id_override.strip("/")
            self.session = BenchmarkRecord(
                map_id=map_id,
                source_map_id=source_map_id,
                map_spec_path=self.map_yaml,
            )
            self.lifecycle = BenchmarkLifecycle(self.session)
            self.lifecycle.run_transition(
                self.console,
                f"map {source_map_id}",
                post_wait=self.map_load_wait_s,
                apply_events=False,
            )
            self.lifecycle.init_pbench(
                self.console,
                start_life=True,
            )
        elif self.map_id_override:
            self.console.send(f"map {self.map_id_override.strip('/')}")
            time.sleep(self.map_load_wait_s)

        self.pcontrol = PortalWindowController(
            window_title=self.window_title,
            dbg=False,
        )
        self._prepare_game_window(check_console=True)
        if self.control == "api":
            self.controller = GameController(self.pcontrol, self.console)
            self.executor = ActionDispatch(self.controller)
            self.console.send("setpause")
        else:
            self.console.send("unpause")

        write_jsonl(
            self.log_fp,
            {
                "type": "run_start",
                "interface": f"human_{self.control}",
                "mode": self.mode,
                "map_yaml": (
                    relative_reference(self.map_yaml, self.run_dir) if self.map_yaml else None
                ),
                "completion_source": (
                    "final_progress_event" if self.benchmark else "human_manual_label"
                ),
            },
        )
        self.event_thread = threading.Thread(
            target=self._event_loop,
            name="human-control-events",
            daemon=True,
        )
        self.event_thread.start()

    def _prepare_game_window(self, *, check_console: bool = False) -> None:
        """Hide GameUI, raise Portal, and wait for foreground focus to settle.

        Browser clicks necessarily move focus away from Portal on Windows.
        Input injection is intentionally rejected by the platform backend unless
        Portal is foreground, so this must run before every capture and action.
        """

        if self.console is None or self.pcontrol is None:
            raise RuntimeError("Portal control is not ready")
        self.console.send("gameui_hide")
        if check_console:
            token = "PBENCH_HUMAN_CONTROL_READY"
            response = self.console.command(f"echo {token}", timeout=3.0)
            if token not in response:
                raise RuntimeError("Portal netconsole readiness check failed")
        self.pcontrol.activate_window()
        if self.focus_wait_s > 0:
            time.sleep(self.focus_wait_s)

    @staticmethod
    def _foreground_window() -> int | None:
        """Return the current Win32 foreground handle when available."""

        if sys.platform != "win32":
            return None
        try:
            import win32gui

            return int(win32gui.GetForegroundWindow())
        except Exception:
            return None

    def _restore_foreground_window(self, window_handle: int | None) -> None:
        """Return focus to the window that initiated the browser request."""

        if sys.platform != "win32" or not window_handle:
            return
        try:
            from pbench.env.platform.windows import _PyWin32Api

            win32 = _PyWin32Api()
            if win32.is_window(window_handle):
                win32.activate_window(window_handle)
        except Exception as exc:
            self.last_error = f"failed to return foreground control: {exc}"

    def _finish_api_interaction(self, previous_window: int | None) -> None:
        """Pause Portal, release injected input, then restore the user's window."""

        cleanup_errors = []
        if self.console is not None:
            try:
                self.console.send("setpause")
            except Exception as exc:
                cleanup_errors.append(f"pause failed: {exc}")
        if self.pcontrol is not None:
            try:
                self.pcontrol.release_all()
            except Exception as exc:
                cleanup_errors.append(f"input release failed: {exc}")
        # setpause is fire-and-forget over netconsole. Give Portal a short
        # moment to consume it before another desktop window receives focus.
        if self.pause_settle_wait_s > 0:
            time.sleep(self.pause_settle_wait_s)
        self._restore_foreground_window(previous_window)
        if cleanup_errors:
            self.last_error = "; ".join(cleanup_errors)

    def _event_loop(self) -> None:
        while not self.stopped:
            try:
                with self.lock:
                    if self.console is None:
                        return
                    self._append_vscript_output(self.console.poll_raw_text())
                    events = self.console.poll_events()
                    for event in events:
                        if self.session is not None:
                            applied = self.session.apply_event(event)
                            if self.session.is_final_progress_event(event):
                                self.completed = True
                                self.stopped = True
                                self.completion_source = "final_progress_event"
                                self.session.end_current_life(
                                    event.get("life_time"), append_next=False
                                )
                            elif applied.get("event_type") == "time_is_up":
                                self.stopped = True
                                self.completion_source = "time_is_up"
                                self.session.end_current_life(
                                    event.get("life_time"), append_next=False
                                )
                            event_record = {
                                "type": "benchmark_event",
                                "event": to_jsonable(event),
                            }
                            self.history.append(event_record)
                            self.history = self.history[-100:]
                            if (
                                applied.get("event_type") == "player_death"
                                and not self.stopped
                                and self.lifecycle is not None
                            ):
                                self.lifecycle.restore_after_player_death(
                                    self.console,
                                    respawn_wait=0.0,
                                    load_timeout=20.0,
                                    load_poll=0.05,
                                    mapspawn_event_type="mapspawn_ready",
                                    setup_player_death=True,
                                    init_timeout=10.0,
                                    init_poll=0.05,
                                    time_limit_seconds=self.session.time_limit_seconds,
                                )
                                self.console.send(
                                    "setpause" if self.control == "api" else "unpause"
                                )
                        if self.log_fp is not None:
                            write_jsonl(
                                self.log_fp,
                                {"type": "benchmark_event", "event": event},
                            )
            except Exception as exc:
                self.last_error = f"event polling failed: {exc}"
            time.sleep(0.05)

    @staticmethod
    def _append_output(buffer: list[str], text: str) -> None:
        if text:
            buffer.append(text.rstrip())
            del buffer[:-100]

    def _append_vscript_output(self, text: str) -> None:
        self._append_output(self.vscript_output, text)

    def _append_python_output(self, value: Any) -> None:
        text = value if isinstance(value, str) else json.dumps(
            to_jsonable(value), ensure_ascii=False, indent=2
        )
        self._append_output(self.python_output, text)

    def _reset_api_outputs(self) -> None:
        """Start one API call with empty web consoles and no stale wire text."""
        self.vscript_output.clear()
        self.python_output.clear()
        poll_raw_text = getattr(self.console, "poll_raw_text", None)
        if callable(poll_raw_text):
            # Drain text emitted before this call so the VScript panel contains
            # only output attributable to the API operation about to run.
            poll_raw_text()

    def _collect_vscript_output(self) -> None:
        poll_raw_text = getattr(self.console, "poll_raw_text", None)
        if callable(poll_raw_text):
            self._append_vscript_output(poll_raw_text())

    @staticmethod
    def _segmentation_for_display(segmentation: dict[str, Any]) -> dict[str, Any]:
        """Return the perception JSON without verbose drawing segments."""
        return {
            **segmentation,
            "objects": [
                {key: value for key, value in item.items() if key != "segments"}
                for item in segmentation["objects"]
            ],
        }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            # Benchmark events can contain progress identifiers. Keep them in
            # decisions.jsonl/events.json for evaluation, but do not give the human
            # additional oracle-like feedback that the VLM does not receive.
            visible_history = [
                record
                for record in self.history
                if record.get("type") != "benchmark_event"
            ]
            return {
                "control": self.control,
                "mode": self.mode,
                "benchmark": self.benchmark,
                "map_yaml": str(self.map_yaml) if self.map_yaml else None,
                "env_step": self.env_step,
                "completed": self.completed,
                "stopped": self.stopped,
                "completion_source": self.completion_source,
                "history": list(visible_history[-30:]),
                "vscript_output": "\n".join(self.vscript_output),
                "python_output": "\n".join(self.python_output),
                "last_error": self.last_error,
                "run_dir": str(self.run_dir) if self.run_dir else None,
                "actions": _action_catalog() if self.control == "api" else [],
            }

    def capture_png(self, width: int = 960, height: int = 540) -> bytes:
        import cv2

        with self.lock:
            if self.pcontrol is None:
                raise RuntimeError("Portal controller is not ready")
            previous_window = self._foreground_window()
            if self.console is not None and self.control == "api":
                self.console.send("setpause")
            try:
                self._prepare_game_window()
                frame = self.pcontrol.capture_window_bgr((width, height))
            finally:
                if self.control == "api":
                    self._finish_api_interaction(previous_window)
                else:
                    self._restore_foreground_window(previous_window)
        ok, encoded = cv2.imencode(".png", frame)
        if not ok:
            raise RuntimeError("failed to encode game frame")
        return encoded.tobytes()

    def execute_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.control != "api":
            raise ValueError("high-level actions are disabled in native mode")
        with self.lock:
            if self.stopped:
                raise RuntimeError("the session has stopped")
            if self.executor is None or self.console is None:
                raise RuntimeError("action executor is not ready")
            name = payload.get("name")
            arguments = payload.get("arguments", {})
            if not isinstance(arguments, dict):
                raise TypeError("action arguments must be an object")
            entity_info = arguments.get("entity_info")
            obj_frame_id = arguments.get("obj_frame_id")
            if entity_info is not None and name not in _HUMAN_ENTITY_SELECTION_ACTIONS:
                raise ValueError(f"action {name!r} does not accept entity_info")
            if name in _HUMAN_ENTITY_SELECTION_ACTIONS:
                if (entity_info is None) == (obj_frame_id is None):
                    raise ValueError(
                        "provide exactly one of entity_info or obj_frame_id"
                    )
            if entity_info is not None and self.controller is None:
                raise RuntimeError("API controller is not ready")
            self._reset_api_outputs()
            started = time.perf_counter()
            previous_window = self._foreground_window()
            try:
                self._prepare_game_window()
                self.console.send("unpause")
                if entity_info is not None:
                    result = getattr(self.controller, str(name))(entity_info)
                else:
                    result = self.executor.execute(payload)
            finally:
                self._collect_vscript_output()
                self._finish_api_interaction(previous_window)
            self.env_step += 1
            record = {
                "type": "human_action",
                "interface": "human_api",
                "env_step": self.env_step,
                "action": to_jsonable(payload),
                "result": to_jsonable(result),
                "execution_time_s": time.perf_counter() - started,
            }
            self._append_python_output({
                "call": payload.get("name", "unknown_action"),
                "arguments": payload.get("arguments", {}),
                "result": to_jsonable(result),
            })
            self.history.append(record)
            self.history = self.history[-100:]
            if self.log_fp is not None:
                write_jsonl(self.log_fp, record)
            return record

    def inspect_visible_instances(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Query and visualize instance-level annotations in the current view."""

        if self.control != "api":
            raise ValueError("instance perception is disabled in native mode")
        with self.lock:
            if self.stopped:
                raise RuntimeError("the session has stopped")
            if self.controller is None or self.console is None or self.pcontrol is None:
                raise RuntimeError("instance perception controller is not ready")

            width = int(payload.get("width", 960))
            height = int(payload.get("height", 540))
            max_distance = float(payload.get("max_distance", 4096.0))
            visibility_mode = str(payload.get("visibility_mode", "all_corners"))
            draw_bbox_type = str(payload.get("draw_bbox_type", "3d"))
            batch_size = int(payload.get("batch_size", 2))
            source = payload.get("source", "generic")
            if source not in {"generic", "scene"}:
                raise ValueError("segmentation source must be 'generic' or 'scene'")
            classnames = payload.get("classnames")
            if not 1 <= width <= 3840 or not 1 <= height <= 2160:
                raise ValueError("instance image size is out of range")
            if draw_bbox_type not in {"2d", "3d"}:
                raise ValueError("draw_bbox_type must be '2d' or '3d'")
            if classnames in (None, []):
                selected_classnames = None
            elif isinstance(classnames, list) and all(
                isinstance(item, str) and item for item in classnames
            ):
                selected_classnames = tuple(classnames)
            else:
                raise ValueError("classnames must be a JSON array of non-empty strings")

            self._reset_api_outputs()
            previous_window = self._foreground_window()
            started = time.perf_counter()
            try:
                self.console.send("setpause")
                self._prepare_game_window()
                image_size = (width, height)
                segment = (
                    self.controller.get_scene_perception
                    if source == "scene" else self.controller.get_perception
                )
                segmentation = segment(
                    image_size,
                    max_distance=max_distance,
                    classnames=selected_classnames,
                    visibility_mode=visibility_mode,
                    batch_size=batch_size,
                )
                namespace = self.map_id_override or (
                    _map_info(self.map_yaml)[0] if self.map_yaml else str(self.run_dir or self.output_dir))
                visible_ids = {}
                for item in segmentation["objects"]:
                    info = item["entity_info"]
                    item["obj_global_id"] = make_object_id(
                        namespace, info.get("targetname"), info.get("entity_index"),
                        info.get("prop_class"))
                    visible_ids[item["obj_global_id"]] = item["bbox_label"]
                    item["obj_frame_id"] = item["bbox_label"]
                bind_frames = getattr(self.controller, "bind_visible_frame_ids", None)
                if bind_frames is not None:
                    bind_frames(segmentation["snapshot_id"],
                                [item["obj_frame_id"] for item in segmentation["objects"]])
                bind_ids = getattr(self.controller, "bind_visible_object_ids", None)
                if bind_ids is not None:
                    bind_ids(segmentation["snapshot_id"], visible_ids)
                self._append_python_output(
                    self._segmentation_for_display(segmentation)
                )
                projections = tuple(
                    ProjectedInstance(
                        instance_id=item["bbox_label"],
                        targetname=item["entity_info"]["targetname"] or "",
                        classname=item["entity_info"]["prop_class"],
                        entity_index=item["entity_info"]["entity_index"],
                        bbox_2d=item.get("bbox_2d"),
                        segments=tuple(
                            (tuple(segment[0]), tuple(segment[1]))
                            for segment in item["segments"]
                        ),
                    )
                    for item in segmentation["objects"]
                )
                background = self.pcontrol.capture_window_bgr(image_size)
                overlay = self.controller.draw_instance_bboxes(
                    InstanceProjectionResult(
                        instances=tuple(projections),
                        instance_id_to_targetname={
                            item.instance_id: item.targetname for item in projections
                        },
                    ),
                    image_size,
                    background_bgr=background,
                    draw_bbox_type=draw_bbox_type,
                )
                import cv2

                ok, encoded = cv2.imencode(".png", overlay)
                if not ok:
                    raise RuntimeError("failed to encode instance overlay")
                self.instance_overlay_png = encoded.tobytes()
                self.instance_overlay_version += 1
            finally:
                self._collect_vscript_output()
                self._finish_api_interaction(previous_window)

            record = {
                "type": "human_perception",
                "interface": "human_api",
                "perception": "visible_instance_projection",
                "segmentation": segmentation,
                "instance_count": len(segmentation["objects"]),
                "execution_time_s": time.perf_counter() - started,
                "overlay_version": self.instance_overlay_version,
            }
            self.history.append(record)
            self.history = self.history[-100:]
            if self.log_fp is not None:
                write_jsonl(self.log_fp, record)
            return record

    def finish_manual(self, outcome: str) -> None:
        if self.benchmark:
            raise ValueError("benchmark mode completion is owned by progress events")
        if outcome not in {"success", "failure", "unlabeled"}:
            raise ValueError("invalid manual outcome")
        with self.lock:
            self.completed = outcome == "success"
            self.stopped = True
            self.completion_source = f"human_manual_{outcome}"
            record = {
                "type": "manual_finish",
                "outcome": outcome,
                "completion_source": self.completion_source,
            }
            self.history.append(record)
            if self.log_fp is not None:
                write_jsonl(self.log_fp, record)

    def close(self) -> None:
        with self.lock:
            self.stopped = True
            if self.console is not None:
                try:
                    self.console.send("setpause")
                except Exception:
                    pass
            if self.controller is not None:
                try:
                    self.controller.uncrouch()
                except Exception:
                    pass
            if self.pcontrol is not None:
                try:
                    self.pcontrol.release_all()
                except Exception:
                    pass
            if self.session is not None and self.run_dir is not None:
                if self.lifecycle is not None and self.console is not None:
                    try:
                        self.lifecycle.finalize_current_life(self.console)
                    except (AttributeError, RuntimeError, TimeoutError, ValueError):
                        pass  # Missing endpoint remains explicit in effort diagnostics.
                self.session.save_json(self.run_dir / "events.json")
            if self.log_fp is not None and not self.log_fp.closed:
                write_jsonl(
                    self.log_fp,
                    {
                        "type": "run_end",
                        "interface": f"human_{self.control}",
                        "mode": self.mode,
                        "env_step": self.env_step,
                        "completed": self.completed,
                        "completion_source": self.completion_source,
                    },
                )
                self.log_fp.close()
            if self.console is not None:
                self.console.close()


STATE: HumanControlState | None = None


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(HERE / "static"), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def end_headers(self) -> None:
        # This is a local development panel whose HTML/JS changes frequently.
        # Disable caching for static files as well as API responses so a normal
        # refresh cannot leave the browser on an older control surface.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def _json(self, payload: Any, status: int = 200) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 100_000:
            raise ValueError("request body is too large")
        value = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def do_GET(self) -> None:
        assert STATE is not None
        path = urlparse(self.path).path
        if path == "/api/state":
            self._json(STATE.snapshot())
            return
        if path == "/api/frame":
            try:
                payload = STATE.capture_png()
            except RuntimeError as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if path == "/api/instance-overlay":
            with STATE.lock:
                payload = STATE.instance_overlay_png
            if payload is None:
                self._json(
                    {"error": "no instance overlay has been generated"},
                    HTTPStatus.NOT_FOUND,
                )
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        super().do_GET()

    def do_POST(self) -> None:
        assert STATE is not None
        try:
            if self.path == "/api/action":
                self._json(STATE.execute_action(self._body()))
                return
            if self.path in {"/api/segmentation", "/api/instance-segmentation"}:
                self._json(STATE.inspect_visible_instances(self._body()))
                return
            if self.path == "/api/manual-finish":
                STATE.finish_manual(str(self._body().get("outcome", "")))
                self._json({"ok": True})
                return
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except (TypeError, ValueError, RuntimeError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Human high-level API or native-control PortalBench panel"
    )
    parser.add_argument("--control", choices=("api", "native"), required=True)
    parser.add_argument(
        "--map-yaml",
        default=None,
        help="Optional benchmark map spec; omission enables free-play mode",
    )
    parser.add_argument(
        "--map-id",
        default=None,
        help="Optional Portal source map override; useful for free play",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--netconport", type=int, default=2000)
    parser.add_argument("--window-title", default="PORTAL 2 - Direct3D 9")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--output-dir", default="data/tmp/pbench_human_control")
    parser.add_argument("--map-load-wait", type=float, default=3.0)
    parser.add_argument(
        "--focus-wait",
        type=float,
        default=0.3,
        help="Seconds to wait after raising Portal before capture/input",
    )
    parser.add_argument("--no-browser", action="store_true")
    return parser


def main() -> int:
    global STATE
    args = build_parser().parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        raise ValueError("only a local Portal netconsole is allowed")
    map_yaml = Path(args.map_yaml).expanduser().resolve() if args.map_yaml else None
    if map_yaml is not None and not map_yaml.is_file():
        raise FileNotFoundError(f"map YAML not found: {map_yaml}")
    if args.focus_wait < 0:
        raise ValueError("focus wait must be non-negative")

    STATE = HumanControlState(
        control=args.control,
        map_yaml=map_yaml,
        host=args.host,
        netconport=args.netconport,
        window_title=args.window_title,
        output_dir=Path(args.output_dir).expanduser().resolve(),
        map_id_override=args.map_id,
        map_load_wait_s=args.map_load_wait,
        focus_wait_s=args.focus_wait,
    )
    STATE.start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(
        f"Human control panel: {url} "
        f"(control={args.control}, mode={STATE.mode})",
        flush=True,
    )
    print(f"Run output: {STATE.run_dir}", flush=True)
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        STATE.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
