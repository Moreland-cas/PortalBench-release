"""Local web server that advances a baseline one confirmed action at a time."""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import threading
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse
import webbrowser

from pbench.experiments.run_config import load_experiment_config
from pbench.env.benchmark.actions import get_action_catalog, ActionBatch, action_list_schema
from pbench.control.actions.catalog import EGOCENTRIC_ACTION_NAMES
from pbench.experiments.runner import ExpRunner, AgentDecision
from pbench.experiments.runtime_factory import create_runtime
from pbench.experiments.provenance import public_settings


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _restore_review_ui(runtime) -> None:
    try:
        runtime.setpause()
    finally:
        runtime.console.command("gameui_activate; setpause")


class SupervisedExperimentRun(ExpRunner):
    """Experiment run with deterministic Portal capture and segmentation."""

    def _activate_game(self) -> None:
        self.runtime.activate_window()
        # Source may clear pause when hiding its menu. Reassert pause in the
        # same engine command buffer, before another simulation frame runs.
        self.runtime.console.command("gameui_hide; setpause", timeout=3.0)

    def _before_action(self) -> None:
        self._activate_game()

    def _before_observe(self) -> None:
        self.runtime.setpause()
        first = self._read_capture_time()
        time.sleep(0.15)
        self._capture_time = self._read_capture_time()
        if first != self._capture_time:
            raise RuntimeError("Pause verification failed: game time is still advancing")
        self._activate_game()
        # Give Windows/Desktop composition one short frame to expose Portal
        # and let gameui_hide take effect before the screen-region capture.
        time.sleep(0.1)
        self._verify_capture_time(stage="window/menu preparation")

    def _read_capture_time(self) -> float:
        marker = "__PBENCH_SUPERVISED_TIME__"
        output = self.runtime.console.command(
            f'script printl("{marker}" + format("%.9f", Time()))', timeout=3.0,
        )
        values = [line.strip()[len(marker):] for line in output.splitlines()
                  if line.strip().startswith(marker)]
        if len(values) != 1:
            raise RuntimeError("Cannot verify game pause: missing game-time response")
        value = float(values[0])
        if not math.isfinite(value):
            raise RuntimeError("Cannot verify game pause: invalid game time")
        return value

    def _verify_capture_time(self, *, stage: str = "observation capture") -> None:
        current = self._read_capture_time()
        if current != self._capture_time:
            raise RuntimeError(
                f"Game time changed during {stage}; frame discarded "
                f"(expected={self._capture_time:.9f}, actual={current:.9f}, "
                f"delta={current - self._capture_time:.9f}s)"
            )

    def _observe(self):
        try:
            observation = super()._observe()
        except BaseException:
            try:
                _restore_review_ui(self.runtime)
            except Exception:
                pass
            raise
        _restore_review_ui(self.runtime)
        return observation

    def _enrich_observation(
        self,
        observation,
    ):
        self._verify_capture_time()
        observation = super()._enrich_observation(observation)
        self._verify_capture_time()
        return observation


class SupervisedRunState:
    """Thread-safe HTTP facade over one supervised ``ExpRunner``."""

    def __init__(self, run: ExpRunner, runtime):
        self.run = run
        self.runtime = runtime
        self.lock = threading.RLock()
        self.busy: str | None = None
        self.last_error: str | None = None
        self._observation_frames: dict[str, tuple[Path, Any, Any, Any]] = {}
        # env_step is unique per observed state within a run, so notebook
        # frame references can address saved observations without agent_step.
        self._frames_by_step: dict[int, tuple[Path, Any, Any, Any]] = {}
        # Supervisor-only seen bookkeeping: first env_step at which each
        # targetname appeared in a snapshot, for the seen debug panel.
        self._seen_first: dict[str, int] = {}

    def _remember_frame(
        self, key: str, env_step: int, frame: tuple[Path, Any, Any, Any],
    ) -> None:
        self._observation_frames.setdefault(key, frame)
        self._frames_by_step.setdefault(env_step, frame)

    def start(self) -> None:
        try:
            self.run.start()
        except Exception as exc:
            if self.run.run_dir is not None and self.run.summary is None:
                self.run.fail(exc)
            raise
        finally:
            _restore_review_ui(self.runtime)

    def _seen_debug(self) -> dict[str, Any] | None:
        """Supervisor-only seen panel data; never part of agent observations.

        Human-readable names come from the map spec's seen entries, whose
        ``id`` keeps the YAML alias alongside the normalized ``targetname``.
        """
        record = getattr(getattr(self.run, "environment", None), "record", None)
        if record is None or record.map_spec is None:
            return None
        display_names = {
            str(entry["targetname"]): str(entry["id"])
            for entry in record.map_spec.get("seen") or []
            if entry.get("targetname") and entry.get("id")
            and entry["id"] != entry["targetname"]
        }
        first_life: dict[str, int] = {}
        for life in record.lives:
            for targetname in life.seen:
                first_life.setdefault(targetname, life.life_id)
        env_step = self.run.env_step
        seen: list[dict[str, Any]] = []
        for targetname in record.seen_across_lives:
            if targetname not in self._seen_first:
                self._seen_first[targetname] = env_step
            seen.append({
                "name": display_names.get(targetname, targetname),
                "targetname": targetname,
                "life_id": first_life.get(targetname),
                "first_env_step": self._seen_first[targetname],
                "new": self._seen_first[targetname] == env_step,
            })
        return {
            "seen": seen,
            "new_seen": [entry for entry in seen if entry["new"]],
            "env_step": env_step,
        }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            observation = self.run.current_observation
            if observation is not None and self.run.observation_image_path is not None:
                self._remember_frame(
                    f"{observation.env_step}:{observation.agent_step}",
                    observation.env_step,
                    (Path(self.run.observation_image_path), observation.segmentation,
                     observation.frame_ref, observation.game_time_seconds),
                )
            return {
                **self.run.snapshot(),
                "busy": self.busy,
                "last_error": self.last_error,
                "supervised": True,
                "seen_debug": self._seen_debug(),
            }

    def _operate(self, name: str, operation: Callable[[], Any]) -> dict[str, Any]:
        with self.lock:
            if self.busy is not None:
                raise RuntimeError(f"another operation is running: {self.busy}")
            self.busy = name
            self.last_error = None
        try:
            operation()
            if self.run.is_finished:
                self.run.finish()
        except Exception as exc:
            with self.lock:
                self.last_error = f"{type(exc).__name__}: {exc}"
            if self.run.run_dir is not None and self.run.summary is None:
                self.run.fail(exc)
            raise
        finally:
            try:
                _restore_review_ui(self.runtime)
            finally:
                with self.lock:
                    self.busy = None
        return self.snapshot()

    def infer_action(self) -> dict[str, Any]:
        return self._operate("infer_action", self.run.infer_action)

    def execute_action(self) -> dict[str, Any]:
        return self._operate(
            "execute_action", self.run.execute_pending_action
        )

    def execute_selected(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a manual batch under the configured decision limits."""
        with self.lock:
            if self.run.phase != "observation_ready":
                raise RuntimeError("an observation must be ready before selecting an action")
            observation = self.run.current_observation
            if payload.get("frame_ref") != observation.frame_ref:
                raise ValueError("stale observation: refresh the current frame before choosing an action")
            action = ActionBatch.from_value(payload).validate(
                max_actions=self.run.config.run.max_actions_per_decision,
                allow_grounded=self.run.config.run.grounded_control,
            )
            self.run.pending_decision = AgentDecision(
                action=action,
                inference_seconds=0.0,
                debug={"source": "manual_action_panel"},
                frame_ref=observation.frame_ref,
                source="manual",
            )
            self.run._write({"type": "manual_action", "frame_ref": observation.frame_ref,
                             "env_step": observation.env_step, "action_source": "manual",
                             "action": payload})
            self.run.phase = "action_ready"
        return self.execute_action()

    def history(self, after: int = 0) -> list[dict[str, Any]]:
        """Replay complete durable records; never consume or mutate the live run."""
        path = self.run.log_path
        if path is None or not path.is_file():
            return []
        with self.lock:
            records = []
            with path.open(encoding="utf-8") as stream:
                for index, line in enumerate(stream, 1):
                    if not line.endswith("\n"):
                        break
                    record = json.loads(line)
                    record.setdefault("record_id", index)
                    if record.get("type") == "observation" and record.get("obs_path"):
                        key = f"{record['env_step']}:{record['agent_step']}"
                        root = path.parent.resolve()
                        image_path = Path(record["obs_path"])
                        if not image_path.is_absolute():
                            image_path = root / image_path
                        image_path = image_path.resolve()
                        if not image_path.is_relative_to(root):
                            image_path = root / Path(record["obs_path"]).name
                        segments = record.get("perception")
                        self._remember_frame(key, record["env_step"], (
                            image_path, segments,
                            {"life_id": record["life_id"], "env_step": record["env_step"]},
                            record.get("game_time_seconds"),
                        ))
                    if record["record_id"] > after:
                        records.append(record)
            return records

    def stop(self) -> dict[str, Any]:
        return self._operate("stop", self.run.stop)

    def observation_image(self, key: str | None = None, *, segmentation: bool = False) -> bytes:
        """Serve one archived frame by chat key (``env:agent``) or env_step."""
        with self.lock:
            if key is not None:
                frame = self._observation_frames.get(key)
                if frame is None and key.isdigit():
                    frame = self._frames_by_step.get(int(key))
                if frame is None:
                    raise FileNotFoundError(f"unknown observation: {key}")
                path_value, segments, frame_ref, game_time = frame
            else:
                path_value = self.run.observation_image_path
                observation = self.run.current_observation
                segments = observation.segmentation if observation is not None else None
                frame_ref = observation.frame_ref if observation is not None else None
                game_time = (observation.game_time_seconds
                             if observation is not None else None)
        if path_value is None:
            raise FileNotFoundError("the current observation has no saved image")
        path = Path(path_value)
        if not path.is_file():
            raise FileNotFoundError(path)
        if segmentation or frame_ref is not None:
            if segmentation and segments is None:
                raise FileNotFoundError("this observation has no segmentation")
            import cv2
            from pbench.control.perception.rendering import (
                ANNOTATION_REFERENCE_HEIGHT,
                draw_frame_label,
                draw_perception_bboxes,
                frame_label_bounds,
            )

            background = cv2.imread(str(path))
            if background is None:
                raise FileNotFoundError(f"cannot read observation image: {path}")
            # Archived frames arrive at the model image size, not the capture
            # size the annotation dimensions were designed for; mirror the
            # payload renderer so the page shows glyph sizes the agent saw.
            annotation_scale = background.shape[0] / ANNOTATION_REFERENCE_HEIGHT
            if frame_ref is not None:
                overlay = draw_frame_label(
                    background, **frame_ref,
                    game_time_seconds=game_time,
                )
            else:
                overlay = background
            if segmentation:
                external = segments.get("exteroception", segments)
                render_mode = ("3d" if any(
                    "bbox_3d_segments" in item for item in external.get("objects", ())
                ) else "2d")
                reserved = (() if frame_ref is None else (frame_label_bounds(
                    (background.shape[1], background.shape[0]), **frame_ref,
                    game_time_seconds=game_time,
                ),))
                # The overlay is supervisor-only: boxes, tags, and grid
                # numbers draw at twice the payload scale for human reading.
                overlay = draw_perception_bboxes(
                    segments, overlay, reserved_label_regions=reserved,
                    draw_bbox_type=render_mode,
                    annotation_scale=annotation_scale * 2,
                )
                if frame_ref is not None:
                    overlay = draw_frame_label(
                        overlay, **frame_ref,
                        game_time_seconds=game_time,
                    )
            ok, encoded = cv2.imencode(".png", overlay)
            if not ok:
                raise RuntimeError("failed to encode segmentation image")
            return encoded.tobytes()
        return path.read_bytes()

    def agent_protocol(self) -> dict[str, Any]:
        """Expose the exact fixed prompt context used by the configured agent."""
        agent = self.run.agent
        observation_policy = self.run.config.environment.observation
        return {
            "task": self.run.config.agent.goal,
            "observation_policy": {
                "perception": observation_policy.perception,
                "geometry_3d": observation_policy.geometry_3d,
                "bbox_render_mode": observation_policy.bbox_render_mode,
                "event_feedback": observation_policy.event_feedback,
                "stable_object_ids": observation_policy.stable_object_ids,
                "solution_plan": observation_policy.solution_plan,
                "predicate": False,
                "progress": False,
                "console": False,
            },
            "shared_protocol_prompt": getattr(agent, "system_prompt", None),
            "method_system_prompt": getattr(agent, "system_prompt", None),
            "harness_settings": public_settings(self.run.config.agent.settings),
            "output_schema": getattr(agent, "output_schema", None) or action_list_schema(
                max_actions=self.run.config.run.max_actions_per_decision,
                include_grounded=self.run.config.run.grounded_control),
            "annotation_type": "engine_object_boxes",
            "method_memory": getattr(agent, "memory_description", "harness_defined"),
        }

    def close(self) -> None:
        try:
            if self.run.summary is None:
                if self.run.is_finished:
                    self.run.finish()
                elif self.run.phase != "created":
                    self.run.stop()
        finally:
            self.runtime.close()


def make_handler(state: SupervisedRunState):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any):
            super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def end_headers(self) -> None:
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

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/history":
                try:
                    after = int(parse_qs(urlparse(self.path).query).get("after", ["0"])[0])
                    if after < 0:
                        raise ValueError("after must be non-negative")
                    self._json(state.history(after))
                except ValueError as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            if path == "/api/state":
                self._json(state.snapshot())
                return
            if path in {"/api/observation-image", "/api/segmentation-image"}:
                try:
                    key = parse_qs(urlparse(self.path).query).get("v", [None])[0]
                    payload = state.observation_image(
                        key, segmentation=path == "/api/segmentation-image"
                    )
                except FileNotFoundError as exc:
                    self._json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if path == "/api/action-catalog":
                # Match the catalog the run's arm actually accepts, so the
                # manual panel can submit composites on extended-control runs.
                self._json([
                    {**item, "category": "egocentric" if item["name"] in EGOCENTRIC_ACTION_NAMES else "grounded"}
                    for item in get_action_catalog(
                        include_grounded=state.run.config.run.grounded_control)
                ])
                return
            if path == "/api/agent-protocol":
                self._json(state.agent_protocol())
                return
            super().do_GET()

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            operations = {
                "/api/infer-action": state.infer_action,
                "/api/execute-action": state.execute_action,
                "/api/stop": state.stop,
            }
            if path == "/api/execute-selected":
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                try:
                    self._json(state.execute_selected(payload))
                except (RuntimeError, ValueError, TypeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
                return
            operation = operations.get(path)
            if operation is None:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                return
            try:
                self._json(operation())
            except (RuntimeError, ValueError) as exc:
                self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
            except Exception as exc:
                self._json(
                    {"error": f"{type(exc).__name__}: {exc}"},
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                )

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect and confirm each action in a VLM baseline run."
    )
    parser.add_argument("config", help="Baseline experiment YAML.")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not 1 <= args.port <= 65535:
        raise ValueError("port must be between 1 and 65535")

    config = load_experiment_config(args.config)
    runtime = create_runtime(config)
    state = None
    try:
        state = SupervisedRunState(
            SupervisedExperimentRun(
                runtime,
                config,
                supervised=True,
            ),
            runtime,
        )
        state.start()
        server = ThreadingHTTPServer(
            ("127.0.0.1", args.port), make_handler(state)
        )
        url = f"http://127.0.0.1:{args.port}"
        print(f"Supervised baseline panel: {url}", flush=True)
        print(f"Run output: {state.run.run_dir}", flush=True)
        if not args.no_browser:
            threading.Timer(0.4, lambda: webbrowser.open(url)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    finally:
        if state is None:
            runtime.close()
        else:
            state.close()
    return 0


__all__ = [
    "SupervisedExperimentRun",
    "SupervisedRunState",
    "build_parser",
    "main",
    "make_handler",
]
