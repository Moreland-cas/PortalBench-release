"""One concrete execution of a configured baseline experiment."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import time
import traceback
import uuid
from typing import Any, Callable

from pbench.env.benchmark.actions import (
    Action, ActionBatch, ActionExecutor,
)
from pbench.control import (
    ControlResult, MAX_ROUND_SECONDS, ResolvedAction,
    declared_round_seconds, resolve_round,
)
from pbench.harnesses.base import Harness as Agent, HarnessConfig as AgentConfig
from pbench.experiments.clock import RunClock
from pbench.experiments.run_config import ExperimentConfig

from pbench.experiments.provenance import public_settings, save_manifest
from pbench.env.benchmark.task import ENV_PROTOCOL_VERSION as AGENT_PROTOCOL_VERSION
from pbench.experiments.recorder import RunRecorder
from pbench.io import to_jsonable
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.observation import AgentObservation
from pbench.env.benchmark.boundary import AgentObservationBoundary, observation_payload, execution_outcome
from pbench.harnesses.base import HarnessResult
from pbench.harnesses.registry import create_harness
from pbench.harnesses.common.trace import record_model_calls


def create_agent(config: AgentConfig) -> Agent:
    """Load the configured harness."""
    return create_harness(config)


def _safe_debug_value(value: Any) -> Any:
    converted = to_jsonable(value)
    try:
        json.dumps(converted, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)
    return converted


def agent_debug_snapshot(agent: Agent) -> dict[str, Any]:
    """Return optional method diagnostics without extending the agent contract."""
    fields = (
        "last_raw_response",
        "last_memory_update",
        "last_perception",
        "world_state",
        "current_plan",
        "last_executor_result",
        "last_verify_result",
        "last_action",
        "last_request",
        "last_decision_error",
    )
    return {
        name: _safe_debug_value(getattr(agent, name))
        for name in fields
        if hasattr(agent, name) and getattr(agent, name) is not None
    }


def _persistent_agent_debug(debug: dict[str, Any] | None, parse_error: str) -> dict[str, Any] | None:
    """What of an in-memory debug snapshot belongs in the audit log.

    Normal decisions persist nothing: every field duplicates a dedicated
    record (action/memory_update/model_response) or the run_start prompt. A
    decision that failed to parse keeps the error and the raw response it
    failed on — the friction buckets' forensic context.
    """
    if not parse_error or not debug:
        return None
    keep = ("last_decision_error", "last_raw_response")
    return {name: debug[name] for name in keep if name in debug}


def _terminal_agent_debug(debug: dict[str, Any] | None) -> dict[str, Any] | None:
    """Debug snapshot for terminal agent_error records, minus duplication.

    Keeps method diagnostics that exist nowhere else; drops ``last_request``
    (run_start archives the prompt, the observation record carries the rest).
    """
    if not debug:
        return None
    return {name: value for name, value in debug.items() if name != "last_request"}


@dataclass(frozen=True)
class AgentDecision:
    """One completed ``observation -> action`` inference."""

    action: ActionBatch | None
    inference_seconds: float
    debug: dict[str, Any]
    frame_ref: dict[str, int] | None = None
    source: str = "model"


class ExpRunner:
    """Advance one experiment through explicit observe/decide/execute phases.

    Agent decision time spans from observation readiness until action
    execution. In supervised mode that deliberately includes human review;
    model API latency is also recorded separately.
    """

    def __init__(
        self,
        runtime,
        config: ExperimentConfig,
        *,
        agent: Agent | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        agent_env_factory=PortalBenchEnv,
        supervised: bool = False,
    ):
        self.runtime = runtime
        self.config = config
        observation_policy = config.environment.observation
        self.observation_boundary = AgentObservationBoundary(observation_policy)
        self.agent = agent or create_agent(config.agent)
        # Old callers can inject the stateless native decision component.
        from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
        from pbench.harnesses.pbench_baseline_harness.agent import BaselineHarness
        if isinstance(self.agent, NativeAgent):
            self.agent = BaselineHarness(self.agent)
        self.harness_metrics = {}
        self.interaction_count = 0
        self.monotonic = monotonic
        self.supervised = supervised
        self.clock = RunClock(
            time_limit_seconds=config.run.time_limit_seconds,
            count_agent_time=config.run.count_agent_time,
            monotonic=monotonic,
        )

        # PortalBenchEnv performs the one authoritative bootstrap after the
        # target map loads.  Constructing the controller must not preload a
        # partial VScript stack on the previous map.
        self.controller = runtime.create_game_controller(ensure_vscript=False)
        executor = ActionExecutor(self.controller)
        self.environment = agent_env_factory(runtime, config.environment, executor)

        self.phase = "created"
        self.agent_step = 0
        self.env_step = 0
        self.current_observation: AgentObservation | None = None
        self.observation_image_path: str | None = None
        self.pending_decision: AgentDecision | None = None
        self.timed_out = False
        self.stopped = False
        self.stop_reason: str | None = None
        self.run_dir: Path | None = None
        self.run_id: str | None = None
        self.log_path: Path | None = None
        self.recorder: RunRecorder | None = None
        self.summary: dict[str, Any] | None = None
        self.persistence_error: str | None = None
        self.active_operation: str | None = None
        self.error: dict[str, Any] | None = None
        self.manual_action_count = 0
        self.model_api_seconds = 0.0
        self.model_response_seconds: float | None = 0.0
        self.model_call_count = 0

    @property
    def completed(self) -> bool:
        return bool(self.environment.completed)

    @property
    def is_finished(self) -> bool:
        return self.completed or self.timed_out or self.stopped

    def elapsed_seconds(self) -> float:
        return self.clock.budget_elapsed_seconds(
            self.game_time_seconds(refresh=False)
        )

    def remaining_seconds(self) -> float:
        return self.clock.remaining_seconds(self.game_time_seconds(refresh=False))

    def game_time_seconds(self, *, refresh: bool = False) -> float:
        getter = getattr(self.environment, "game_time_seconds", None)
        if getter is not None:
            return max(0.0, float(getter(refresh=refresh)))
        # Test/custom adapters without a VScript clock retain deterministic
        # behavior by treating non-agent, non-environment wall time as game time.
        return max(
            0.0,
            self.clock.wall_elapsed_seconds()
            - self.clock.current_agent_time_seconds()
            - self.clock.environment_overhead_seconds,
        )

    def _safe_game_time_seconds(self, *, refresh: bool = False) -> float:
        try:
            return self.game_time_seconds(refresh=refresh)
        except Exception:
            return 0.0

    def _write(self, record: dict[str, Any]) -> None:
        if self.recorder is None:
            raise RuntimeError("ExpRunner has not started")
        try:
            self.recorder.write(record)
        except Exception as exc:
            self.persistence_error = f"{type(exc).__name__}: {exc}"
            raise

    def _try_write(self, record: dict[str, Any]) -> None:
        """Persist a record on an error path; a broken disk must not hide
        the error this record is describing."""
        try:
            self._write(record)
        except Exception as exc:
            print(
                f"Warning: failed to persist {record.get('type')} record: "
                f"{type(exc).__name__}: {exc}"
            )

    def _record_model_trace(self, event):
        if event["type"] == "model_request" and getattr(self.agent, "reconstructible_model_requests", False):
            # Not persisted: the request is the run_start system prompt plus
            # the current observation record, verbatim (prompt archival lives
            # in run_start.method_system_prompt; model_config below carries
            # the sampling settings). Persisting it per decision doubled the
            # log size with a constant payload.
            return
        if event["type"] == "model_response":
            # Every complete return consumes budget, before JSON/action parsing.
            # Transport failures and retries remain environment diagnostics.
            self.model_call_count += 1
            seconds = event.get("api_seconds")
            if (type(seconds) in (int, float) and math.isfinite(seconds)
                    and seconds >= 0 and self.model_response_seconds is not None):
                self.model_response_seconds += seconds
            else:
                self.model_response_seconds = None
        if event["type"] in {"model_response", "model_error"}:
            self.model_api_seconds += event.get("api_seconds", 0.0)
        self._write({**event, "agent_step": self.agent_step + 1,
                     "env_step": self.env_step, "frame_ref": self.current_observation.frame_ref})

    def start(self) -> AgentObservation:
        from pbench.live_status import update_live
        update_live(phase='preparing_environment', force=True,
                    game_time_limit_seconds=self.config.run.time_limit_seconds,
                    max_interactions=self.config.run.max_interactions,
                    max_model_calls=self.config.run.max_model_calls)
        if self.phase != "created":
            raise RuntimeError("ExpRunner.start() may only be called once")

        map_name = self.config.environment.map_yaml.stem
        run_id = self.config.run.run_id or uuid.uuid4().hex
        run_name = (
            f"{self.config.agent.method}-{map_name.replace('/', '-')}-"
            f"{time.strftime('%Y-%m-%d-%H-%M-%S')}-{run_id}"
        )
        run_dir = (self.config.run.output_dir if self.config.run.output_layout == "direct"
                   else self.config.run.output_dir / run_name)
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            recorder = RunRecorder(run_dir, run_id)
        except Exception as exc:
            self.persistence_error = f"{type(exc).__name__}: {exc}"
            raise
        # Assign only after every fallible step: a partially initialized run
        # must stay "not started" so fail() cannot mask the original error.
        self.run_dir = run_dir
        self.log_path = recorder.log_path
        self.recorder = recorder
        self.run_id = run_id
        self.active_operation = "environment_prepare"
        try:
            save_manifest(self.run_dir / "manifest.json", self.config, supervised=self.supervised,
                          run_id=run_id)
        except Exception as exc:
            self.persistence_error = f"{type(exc).__name__}: {exc}"
            raise
        record = self.environment.prepare(
            python_time_limit_seconds=self.config.run.time_limit_seconds,
            run_id=run_id,
        )
        record.count_agent_time = self.config.run.count_agent_time
        self.observation_boundary.bind_map(record.map_id, record.map_spec)
        self.clock.start()
        configure = getattr(self.environment, "configure_time_sources", None)
        if configure is not None:
            configure(
                wall_elapsed=self.clock.wall_elapsed_seconds,
                agent_time=self.clock.current_agent_time_seconds,
                environment_overhead=self.clock.add_environment_overhead,
                monotonic=self.monotonic,
                model_calls=lambda: self.model_call_count,
            )
        self._write(
            {
                "type": "run_start",
                "method": self.config.agent.method,
                "goal": self.config.agent.goal,
                "map_id": record.map_id,
                "map_yaml": str(self.config.environment.map_yaml),
                "time_limit_seconds": self.config.run.time_limit_seconds,
                "count_agent_time": self.config.run.count_agent_time,
                "timer_owner": "python",
                "supervised": self.supervised,
                "observation_policy": self.config.environment.observation.__dict__,
                "memory_budget": public_settings(self.config.agent.settings.get("memory_budget")),
                "max_actions_per_decision": self.config.run.max_actions_per_decision,
                "grounded_control": self.config.run.grounded_control,
                "max_round_seconds": MAX_ROUND_SECONDS,
                "max_decisions": self.config.run.max_decisions,
                "max_model_calls": self.config.run.max_model_calls,
                "max_interactions": self.config.run.max_interactions,
                "method_system_prompt": getattr(self.agent, "system_prompt", None),
                "method_memory": getattr(self.agent, "memory_description", "harness_defined"),
            }
        )
        model_settings = getattr(self.config.agent, "settings", {}) or {}
        model_record = public_settings(model_settings.get("model")) or {}
        # Overlay the sampling knobs the agent will actually send: a settings
        # dict that omits temperature still goes out as the generic 0
        # default, and the audit record must not disagree with the request.
        for key in ("temperature", "max_tokens", "image_detail", "prompt_cache", "top_p", "top_k", "presence_penalty", "refusal_retry", "response_format", "anti_distillation"):
            if hasattr(self.agent, key):
                model_record[key] = getattr(self.agent, key)
        for key, attr in (("timeout_seconds", "timeout_s"),
                          ("connect_timeout_seconds", "connect_timeout_s"),
                          ("total_timeout_seconds", "total_timeout_s")):
            if hasattr(self.agent, attr):
                model_record[key] = getattr(self.agent, attr)
        self._write(
            {
                "type": "model_config",
                # Sampling settings once per run (api_key redacted); replaces
                # the per-decision model_request records. The prompt itself is
                # archived in run_start.method_system_prompt.
                "model": model_record,
                "response_format": getattr(self.agent, "request_response_format", {"type": "json_object"}),
            }
        )
        observation = self._observe()
        self.active_operation = None
        return observation

    def _mark_timeout_if_needed(self) -> bool:
        if self.elapsed_seconds() < self.config.run.time_limit_seconds:
            return False
        check = getattr(self.environment, "check_termination", None)
        if check is not None:
            check()
        if self._completion_within_budget():
            self.phase = "finished"
            self.stop_reason = "completed"
            return True
        self.timed_out = True
        self.stop_reason = "time_limit"
        self.phase = "finished"
        return True

    def _completion_within_budget(self) -> bool:
        if not self.completed:
            return False
        completion_budget = getattr(
            self.environment,
            "completion_budget_seconds",
            lambda **_: self.elapsed_seconds(),
        )(count_agent_time=self.config.run.count_agent_time)
        return (
            completion_budget is not None
            and completion_budget <= self.config.run.time_limit_seconds
        )

    def _before_action(self) -> None:
        """Optional mode-specific preparation immediately before an action."""

    def _before_observe(self) -> None:
        """Optional mode-specific preparation immediately before capture."""

    def _enrich_observation(
        self,
        observation: AgentObservation,
    ) -> AgentObservation:
        """Attach the benchmark's scene perception when enabled."""
        policy = self.config.environment.observation
        if not policy.perception:
            return observation
        shape = getattr(observation.image, "shape", None)
        if shape is None or len(shape) < 2:
            raise TypeError("benchmark perception requires an array-like RGB observation")
        height, width = int(shape[0]), int(shape[1])
        # Milestone regions are public exactly when the plan channel is: the
        # plan already names them, the box only grounds it spatially.
        segmentation = self.controller.get_scene_perception(
            (width, height), include_volumes=policy.solution_plan,
            include_layout=policy.layout_3d)
        return replace(observation, segmentation=segmentation)

    def _record_harness_result(self, result):
        """Persist opaque diagnostics without interpreting harness memory."""
        self.harness_metrics.update(result.metrics)
        for event in result.events:
            self._write({**event, "agent_step": self.agent_step,
                         "env_step": self.env_step,
                         "frame_ref": self.current_observation.frame_ref})

    def _observe(self) -> AgentObservation:
        from pbench.live_status import update_live
        update_live(phase='observing', force=True,
                    game_time_seconds=self._safe_game_time_seconds(),
                    interaction_count=self.interaction_count,
                    completed_model_calls=self.model_call_count)
        if self.run_dir is None:
            raise RuntimeError("ExpRunner has not started")
        # Detector I/O briefly resumes simulation. Finish probing before the
        # mode-specific pause/capture barrier so its timestamp describes the
        # final paused state used by both RGB and scene perception. Fail-soft
        # by contract -- failed sampling must not confirm a historical link.
        refresh_portal_truth = getattr(
            self.environment, "refresh_portal_truth", None)
        if refresh_portal_truth is not None:
            refresh_portal_truth()
        self._before_observe()
        game_time = self.game_time_seconds(refresh=False)
        elapsed = self.clock.budget_elapsed_seconds(game_time)
        observation = self.environment.observe(
            agent_step=self.agent_step,
            env_step=self.env_step,
            elapsed_seconds=elapsed,
            remaining_seconds=max(
                0.0, self.config.run.time_limit_seconds - elapsed
            ),
            game_time_seconds=game_time,
        )
        limit = self.config.run.max_interactions
        observation = replace(observation, remaining_interactions=(
            None if limit is None else max(0, limit - self.interaction_count)))
        observation = self._enrich_observation(observation)
        self.recorder.save_perception(observation)
        snapshot_id = (observation.segmentation or {}).get("snapshot_id")
        observation = self.observation_boundary.prepare(observation)
        bind_frames = getattr(self.controller, "bind_visible_frame_ids", None)
        if bind_frames is not None and observation.segmentation is not None:
            bind_frames(snapshot_id, [item["obj_frame_id"] for item in
                                     observation.segmentation["objects"]])
        bind_ids = getattr(self.controller, "bind_visible_object_ids", None)
        if bind_ids is not None and observation.segmentation is not None:
            bind_ids(snapshot_id,
                     self.observation_boundary.current_object_ids)
        obs_path = self.recorder.save_image(observation)
        self.current_observation = observation
        self.observation_image_path = obs_path
        self.pending_decision = None
        self._write(
            {
                **observation_payload(observation),
                "type": "observation",
                "frame_ref": observation.frame_ref,
                "agent_step": self.agent_step,
                "env_step": self.env_step,
                "elapsed_seconds": elapsed,
                "game_time_seconds": game_time,
                "obs_path": obs_path,
            }
        )
        self.phase = "finished" if self.completed else "observation_ready"
        if self.completed:
            if self._completion_within_budget():
                self.stop_reason = "completed"
            else:
                self.timed_out = True
                self.stop_reason = "time_limit"
        elif (self.config.run.max_interactions is not None
              and self.interaction_count >= self.config.run.max_interactions):
            self.stopped = True
            self.stop_reason = "interaction_limit"
            self.phase = "finished"
        elif self.agent_step >= self.config.run.max_decisions:
            self.stopped = True
            self.stop_reason = "decision_limit"
            self.phase = "finished"
        elif (self.config.run.max_model_calls is not None
              and self.model_call_count >= self.config.run.max_model_calls):
            # Each decision produces at most one complete model response;
            # failed attempts do not consume this budget.
            self.stopped = True
            self.stop_reason = "model_call_limit"
            self.phase = "finished"
        else:
            self.clock.begin_agent_decision()
        return observation

    def infer_action(self) -> AgentDecision | None:
        """Infer a decision, or finish normally if the budget already expired."""
        from pbench.live_status import update_live
        update_live(phase='preparing_request', force=True,
                    game_time_seconds=self._safe_game_time_seconds(),
                    interaction_count=self.interaction_count,
                    completed_model_calls=self.model_call_count)
        if self.phase != "observation_ready" or self.current_observation is None:
            raise RuntimeError("an observation must be ready before action inference")
        self.active_operation = "infer_action"
        if self._mark_timeout_if_needed():
            self.active_operation = None
            return None

        started = self.monotonic()
        try:
            with record_model_calls(self._record_model_trace):
                action_value = self.agent(self.current_observation)
        except Exception as exc:
            duration = max(0.0, self.monotonic() - started)
            self.clock.add_model_inference(duration)
            from pbench.harnesses.common.model_client import service_error_category
            service_category = service_error_category(exc)
            self._try_write(
                {
                    "type": "model_service_error" if service_category else "agent_error",
                    "error_category": service_category,
                    "agent_step": self.agent_step + 1,
                    "env_step": self.env_step,
                    "agent_inference_seconds": duration,
                    "error": f"{type(exc).__name__}: {exc}",
                    "frame_ref": self.current_observation.frame_ref,
                    "agent_debug": _terminal_agent_debug(agent_debug_snapshot(self.agent)),
                }
            )
            raise

        harness_result = action_value if isinstance(action_value, HarnessResult) else HarnessResult(
            actions=action_value, error=getattr(self.agent, "last_decision_error", ""))
        action_value = harness_result.actions
        duration = max(0.0, self.monotonic() - started)
        self.clock.add_model_inference(duration)
        self.agent_step += 1
        try:
            action = None if action_value is None else ActionBatch.from_value(action_value)
            if action is not None:
                action.validate(max_actions=self.config.run.max_actions_per_decision,
                                allow_grounded=self.config.run.grounded_control)
        except (TypeError, ValueError) as exc:
            action = None
            harness_result = replace(harness_result, actions=None, error=str(exc))
        # The model's part is done: the remaining steps are harness
        # bookkeeping and must not be classified as agent failures.
        self.active_operation = "record_decision"
        decision = AgentDecision(
            action=action,
            inference_seconds=duration,
            debug={**agent_debug_snapshot(self.agent),
                   "last_decision_error": harness_result.error},
            frame_ref=self.current_observation.frame_ref,
        )
        self.pending_decision = decision
        self._record_harness_result(harness_result)
        parse_error = harness_result.error
        self._write(
            {
                "type": "agent_action",
                "agent_step": self.agent_step,
                "env_step": self.env_step,
                "agent_inference_seconds": duration,
                "action": to_jsonable(action),
                "agent_debug": _persistent_agent_debug(decision.debug, parse_error),
                "frame_ref": decision.frame_ref,
                "action_source": decision.source,
                "parse_error": parse_error,
            }
        )
        if not self._mark_timeout_if_needed():
            self.phase = "action_ready"
        self.active_operation = None
        return decision

    def execute_pending_action(self) -> AgentObservation | None:
        from pbench.live_status import update_live
        update_live(phase='executing_action', force=True,
                    game_time_seconds=self._safe_game_time_seconds(),
                    interaction_count=self.interaction_count,
                    completed_model_calls=self.model_call_count)
        if self.phase != "action_ready" or self.pending_decision is None:
            raise RuntimeError("an agent decision must be ready before execution")
        self.active_operation = "execute_action"
        try:
            if self.pending_decision.frame_ref != self.current_observation.frame_ref:
                raise ValueError("stale observation: action does not refer to the current frame_ref")
            if self._mark_timeout_if_needed():
                return None

            action = self.pending_decision.action
            self.clock.finish_agent_decision()
            remaining = self.remaining_seconds()
            if remaining <= 0.0:
                self._mark_timeout_if_needed()
                return None
            self.interaction_count += 1
            if action is not None:
                action.validate(max_actions=self.config.run.max_actions_per_decision,
                                allow_grounded=self.config.run.grounded_control)
                self._before_action()
                # Resolve every observation-frame argument against the
                # decision frame while the game is still paused, so later
                # items cannot shift what earlier turns aimed at.
                controller = getattr(
                    getattr(self.environment, "action_executor", None),
                    "controller", None)
                if controller is not None:
                    plans = resolve_round(action.actions, controller)
                else:
                    plans = [ResolvedAction(action=item)
                             for item in action.actions]
                results = []
                # The round's timed-input budget is enforced while executing,
                # not by pre-validating the batch: each action runs with the
                # still-available slice of MAX_ROUND_SECONDS, so an over-long
                # hold stops hard at the cap and the tail is skipped.
                round_timed_budget = MAX_ROUND_SECONDS
                budget_spent = False
                time_budget_spent = False
                observation_required = False
                begin_trace = getattr(self.environment, "begin_action_trace", None)
                if begin_trace is not None:
                    begin_trace()
                for item, plan in zip(action.actions, plans):
                    remaining = self.clock.remaining_seconds(
                        self.game_time_seconds(refresh=True))
                    if remaining <= 0.0:
                        time_budget_spent = True
                        break
                    item_remaining = min(remaining, max(round_timed_budget, 0.0))
                    if isinstance(plan, ControlResult):
                        # Resolution failed here: the action never started
                        # and everything after it is skipped below.
                        result = plan
                    else:
                        result = self.environment.step(
                            item, remaining_seconds=item_remaining, resolved=plan)
                    results.append(result)
                    feedback = execution_outcome(item, result) if result is not None else None
                    timing = (getattr(self.environment, "last_action_timing", None)
                              if not isinstance(plan, ControlResult) else None)
                    if (feedback is not None and timing is not None
                            and feedback["status"] != "rejected"):
                        feedback["timing"] = dict(timing)
                    self.observation_boundary.record_action(
                        self.current_observation, item, feedback,
                    )
                    if self.pending_decision.source == "manual":
                        self.manual_action_count += 1
                    round_timed_budget -= declared_round_seconds((item,))
                    if getattr(result, "requires_observation", False):
                        observation_required = True
                        break
                    if round_timed_budget <= 0.0 and len(results) < len(action.actions):
                        budget_spent = True
                        break
                    if not getattr(result, "ok", False) or self.completed:
                        break
                if len(results) < len(action.actions):
                    # The round always reports every requested action: the
                    # ones after the stop are listed as skipped.
                    if self.completed:
                        skip_detail = "skipped: task completed"
                    elif time_budget_spent:
                        skip_detail = "skipped: experiment time budget exhausted"
                    elif observation_required:
                        skip_detail = "skipped: observe again after the door crossing attempt"
                    elif budget_spent:
                        skip_detail = ("skipped: the round's timed-input "
                                       f"budget of {MAX_ROUND_SECONDS:g}s was spent")
                    else:
                        skip_detail = "skipped due to previous failure"
                    self.observation_boundary.record_skipped_actions(
                        self.current_observation, action.actions[len(results):],
                        skip_detail)
                finish_trace = getattr(self.environment, "finish_action_trace", None)
                pose_trace = finish_trace() if finish_trace is not None else None
                if pose_trace is not None:
                    self.observation_boundary.record_pose_trace(
                        self.current_observation, pose_trace)
                # One execution round (the whole action list) advances env_step
                # by one, regardless of how many actions ran inside it.
                self.env_step += 1
                self._write(
                    {
                        "type": "action_result",
                        "agent_step": self.agent_step,
                        "env_step": self.env_step,
                        "action": to_jsonable(action),
                        "result": to_jsonable(results),
                        "action_feedback": self.observation_boundary.pending_action_feedback(),
                        "frame_ref": self.pending_decision.frame_ref,
                        "action_source": self.pending_decision.source,
                        "human_confirmed": self.supervised and self.pending_decision.source == "model",
                    }
                )
            else:
                # The decision produced no valid action: report it through the
                # same last_actions channel (action=null, rejected) and keep
                # the one-round-per-observation env_step cadence.
                decision_error = (self.pending_decision.debug or {}).get(
                    "last_decision_error", "")
                self.observation_boundary.record_decision_error(
                    self.current_observation, decision_error or "no action submitted")
                self.env_step += 1

            self.pending_decision = None
            self.game_time_seconds(refresh=True)
            if self.completed:
                if self._completion_within_budget():
                    self.phase = "finished"
                    self.stop_reason = "completed"
                    return None
                self.timed_out = True
                self.stop_reason = "time_limit"
                self.phase = "finished"
                return None
            if self._mark_timeout_if_needed():
                return None
            return self._observe()
        finally:
            self.active_operation = None

    def stop(self) -> dict[str, Any]:
        if not self.is_finished:
            self.stopped = True
            self.stop_reason = "human_stop"
            self.phase = "finished"
        return self.finish()

    def fail(
        self, exc: BaseException, *, status: str | None = None
    ) -> dict[str, Any] | None:
        """Persist a terminal failure; never raise over the original error.

        Returns the persisted summary, or ``None`` when even the terminal
        record could not be written (the caller's exception is authoritative).
        """
        phase = self.active_operation or self.phase
        if status is None:
            status = "agent_error" if phase == "infer_action" else "environment_error"
            # ``action_ready`` covers the window around a pending decision
            # (argument resolution, execution, the follow-up observation);
            # ``execute_pending_action``'s finally clears ``active_operation``
            # while such exceptions propagate, so the phase name is all
            # ``fail()`` sees. Everything there talks to the engine, so it
            # classifies as an environment failure, not a harness bug.
            if phase not in {
                "infer_action",
                "execute_action",
                "environment_prepare",
                "action_ready",
            }:
                status = "internal_error"
            if phase == 'infer_action':
                from pbench.harnesses.common.model_client import service_error_category
                if service_error_category(exc):
                    status = 'model_service_error'
        self.clock.finish_agent_decision()
        self.error = {
            "phase": phase,
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            ),
        }
        if status == 'model_service_error':
            from pbench.harnesses.common.model_client import service_error_category
            self.error['category'] = service_error_category(exc)
            self.error['recovery_stop_reason'] = getattr(exc, 'reason', 'non_retryable')
        self.stop_reason = status
        self.phase = "finished"
        try:
            self.runtime.setpause()
        except Exception:
            pass
        try:
            return self.finish(status=status)
        except Exception as finish_exc:
            self.persistence_error = f"{type(finish_exc).__name__}: {finish_exc}"
            print(
                "Warning: failed to persist run_end record: "
                f"{type(finish_exc).__name__}: {finish_exc}"
            )
            return None

    def finish(self, *, status: str | None = None) -> dict[str, Any]:
        from pbench.live_status import update_live
        update_live(phase='finishing', force=True,
                    game_time_seconds=self._safe_game_time_seconds(),
                    interaction_count=self.interaction_count,
                    completed_model_calls=self.model_call_count)
        if self.summary is not None:
            return self.summary
        if self.phase == "created" or self.run_dir is None or self.log_path is None:
            raise RuntimeError("ExpRunner has not started")
        self.clock.finish_agent_decision()
        game_time = self._safe_game_time_seconds(refresh=True)
        budget_elapsed = self.clock.budget_elapsed_seconds(game_time)
        elapsed = min(self.config.run.time_limit_seconds, budget_elapsed)
        persistence_error = self.persistence_error
        finalization_error = None
        try:
            session_path = self.environment.finish(
                elapsed,
                self.run_dir / "events.json",
            )
        except Exception as exc:
            session_path = self.run_dir / "events.json"
            # finish() also talks to the game. A dead console is map-local,
            # not evidence that the filesystem or batch bookkeeping failed.
            finalization_error = f"{type(exc).__name__}: {exc}"
            record = getattr(self.environment, "record", None)
            if record is not None:
                try:
                    record.save_json(session_path)
                except Exception as fallback_exc:
                    failed_save = f"fallback save failed: {type(fallback_exc).__name__}: {fallback_exc}"
                    persistence_error = "; ".join(filter(None, (persistence_error, failed_save)))
        completed = self.completed and not self.timed_out
        if status is not None:
            stop_reason = status
            completed = False
        elif completed:
            stop_reason = "completed"
        elif self.timed_out:
            stop_reason = "time_limit"
        else:
            stop_reason = self.stop_reason or "stopped"
        self.phase = "finished"
        self.summary = {
            "type": "run_end",
            "run_id": self.run_id,
            "status": stop_reason,
            "completed": completed,
            "timed_out": self.timed_out,
            "stop_reason": stop_reason,
            "completion_reason": getattr(self.environment, "completion_reason", None),
            "terminal_settlement_error": getattr(
                getattr(self.environment, "record", None), "termination_error", None),
            "agent_step": self.agent_step,
            "env_step": self.env_step,
            "elapsed_seconds": elapsed,
            "game_time_seconds": game_time,
            "budget_elapsed_seconds": budget_elapsed,
            "wall_elapsed_seconds": self.clock.wall_elapsed_seconds(),
            "agent_time_seconds": self.clock.agent_time_seconds,
            "model_inference_seconds": self.clock.model_inference_seconds,
            "model_api_seconds": self.model_api_seconds,
            "model_response_seconds": self.model_response_seconds,
            "model_request_recovery_seconds": self.clock.model_inference_seconds,
            "model_call_count": self.model_call_count,
            "max_interactions": self.config.run.max_interactions,
            "manual_action_count": self.manual_action_count,
            "autonomous": not self.supervised and self.manual_action_count == 0,
            "harness_metrics": self.harness_metrics,
            "memory": self.harness_metrics.get("memory"),
            "interaction_count": self.interaction_count,
            "environment_overhead_seconds": self.clock.environment_overhead_seconds,
            "log_path": str(self.log_path),
            "session_path": str(session_path),
            "error": self.error,
            "persistence_error": persistence_error,
            "finalization_error": finalization_error,
            # Portal truth probing is fail-soft by design; surface its
            # failures here so a degraded probe never passes silently.
            "portal_truth_errors": list(getattr(
                self.environment, "portal_truth_errors", ()))[-20:],
        }
        self._write(self.summary)
        if self.config.run.verbose:
            print(json.dumps(self.summary, ensure_ascii=False, indent=2))
        if self.recorder is not None:
            self.recorder.close()
        return self.summary

    def snapshot(self) -> dict[str, Any]:
        observation = self.current_observation
        decision = self.pending_decision
        return {
            "phase": self.phase,
            "method": self.config.agent.method,
            "goal": self.config.agent.goal,
            "map_yaml": str(self.config.environment.map_yaml),
            "count_agent_time": self.config.run.count_agent_time,
            "max_actions_per_decision": self.config.run.max_actions_per_decision,
            "run_dir": None if self.run_dir is None else str(self.run_dir),
            "completed": self.completed,
            "timed_out": self.timed_out,
            "stopped": self.stopped,
            "stop_reason": self.stop_reason,
            "agent_step": self.agent_step,
            "env_step": self.env_step,
            "interaction_count": self.interaction_count,
            "max_interactions": self.config.run.max_interactions,
            "elapsed_seconds": (
                self.elapsed_seconds() if self.clock.started_at is not None else 0.0
            ),
            "game_time_seconds": self._safe_game_time_seconds(refresh=False),
            "remaining_seconds": (
                self.remaining_seconds() if self.clock.started_at is not None else 0.0
            ),
            "agent_time_seconds": self.clock.current_agent_time_seconds(),
            "model_inference_seconds": self.clock.model_inference_seconds,
            "environment_overhead_seconds": self.clock.environment_overhead_seconds,
            "model_response_seconds": self.model_response_seconds,
            "model_request_recovery_seconds": self.clock.model_inference_seconds,
            "observation": (
                None
                if observation is None
                else {
                    **observation_payload(observation),
                    "frame_ref": observation.frame_ref,
                    "agent_step": observation.agent_step,
                    "env_step": observation.env_step,
                    "elapsed_seconds": observation.elapsed_seconds,
                    "remaining_seconds": observation.remaining_seconds,
                    "game_time_seconds": observation.game_time_seconds,
                    "image_available": self.observation_image_path is not None,
                }
            ),
            "decision": (
                None
                if decision is None
                else {
                    "action": to_jsonable(decision.action),
                    "inference_seconds": decision.inference_seconds,
                    "debug": decision.debug,
                    "frame_ref": decision.frame_ref,
                    "action_source": decision.source,
                }
            ),
            "summary": self.summary,
        }


def run_experiment(
    runtime,
    config: ExperimentConfig,
    *,
    agent: Agent | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    agent_env_factory=PortalBenchEnv,
) -> dict[str, Any]:
    """Run one experiment automatically until completion or timeout."""
    run: ExpRunner | None = None
    try:
        run = ExpRunner(
            runtime,
            config,
            agent=agent,
            monotonic=monotonic,
            agent_env_factory=agent_env_factory,
        )
        run.start()
        while not run.is_finished:
            run.infer_action()
            if not run.is_finished:
                run.execute_pending_action()
        return run.finish()
    except BaseException as exc:
        # KeyboardInterrupt/SystemExit must leave a terminal record too, so an
        # interrupted run is distinguishable from a killed one. fail() never
        # raises, so the original exception always propagates.
        status = (
            "interrupted"
            if isinstance(exc, (KeyboardInterrupt, SystemExit))
            else None
        )
        if run is not None and run.run_dir is not None and run.summary is None:
            summary = run.fail(exc, status=status)
            if summary is not None:
                try:
                    exc.pbench_run_summary = summary
                except Exception:
                    pass
        if run is not None:
            persistence_error = getattr(run, 'persistence_error', None)
            # finish() builds its summary before writing run_end. If that
            # write/close fails, do not claim an in-memory summary is durable.
            if run.summary is not None and not hasattr(exc, 'pbench_run_summary'):
                persistence_error = persistence_error or f"{type(exc).__name__}: {exc}"
            if persistence_error:
                exc.pbench_persistence_error = persistence_error
        raise


__all__ = [
    "AgentDecision",
    "ExpRunner",
    "agent_debug_snapshot",
    "create_agent",
    "run_experiment",
]
