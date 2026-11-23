"""Environment-side benchmark adapter for observation/action agent loops."""

from __future__ import annotations

from pathlib import Path
import json
import math
import time
from typing import Any, Callable

from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.observation import AgentObservation, public_events
from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.env.benchmark.pose_trace import ExecutionPoseTrace
from pbench.env.console.parser import ConsoleStreamParser
from pbench.maps.core.map_spec import map_identity_from_yaml


class PortalBenchEnv:
    """Prepare a PBench map and expose structured observe/step operations."""

    def __init__(
        self,
        runtime,
        config: PortalBenchEnvConfig,
        action_executor,
        *,
        lifecycle_factory=BenchmarkLifecycle,
    ):
        self.runtime = runtime
        self.config = config
        self.action_executor = action_executor
        self._lifecycle_factory = lifecycle_factory
        self.record: BenchmarkRecord | None = None
        self.lifecycle: BenchmarkLifecycle | None = None
        self.completed = False
        self._console_parts: list[str] = []
        self._observation_console = ConsoleStreamParser()
        self._events: list[dict[str, Any]] = []
        self._wall_elapsed_source: Callable[[], float] | None = None
        self._agent_time_source: Callable[[], float] | None = None
        self._environment_overhead_sink: Callable[[float], None] | None = None
        self._monotonic: Callable[[], float] = time.monotonic
        self._latest_life_time = 0.0
        self.completion_reason: str | None = None
        self.completion_game_time: float | None = None
        self.completion_agent_time: float | None = None
        self._terminal_confirmed = False
        self._portal_snapshot_client = None
        self.portal_truth_errors: list[str] = []
        self._pose_trace: ExecutionPoseTrace | None = None
        self.last_action_timing: dict[str, Any] | None = None
        self._model_calls_source: Callable[[], int] | None = None

    def begin_action_trace(self) -> None:
        """Start one action list; no sampling runs during inference/observation."""
        options = self.config.observation
        self.last_action_timing = None
        self._pose_trace = (ExecutionPoseTrace(
            capture_pose=options.perception and options.geometry_3d)
            if options.execution_feedback else None)

    def finish_action_trace(self) -> tuple[dict[str, Any], ...] | None:
        trace, self._pose_trace = self._pose_trace, None
        return tuple(trace.samples) if trace is not None and trace.capture_pose else None

    def _begin_traced_action(self) -> None:
        trace = self._pose_trace
        if trace is None:
            return
        record, _ = self._require_prepared()
        index = trace.begin_action(record.current_life_id, record.total_finished_play_time())
        self.runtime.console.command(
            f'script PBench.PoseTrace.BeginAction("{trace.round_id}",'
            f'{index},{record.current_life_id},{str(trace.capture_pose).lower()})')
        self._collect_events()
        if "start_game_time_seconds" not in trace.timings.get(index, {}):
            raise RuntimeError("execution timing unavailable; update the installed benchmark VScript")

    def _end_traced_action(self) -> bool:
        trace = self._pose_trace
        if trace is None:
            return False
        self.runtime.console.command("script PBench.PoseTrace.EndAction()")
        player_died = self._collect_events()
        timing = trace.timings.get(trace.action_index)
        self.last_action_timing = dict(timing) if timing is not None else None
        return player_died

    def configure_time_sources(
        self,
        *,
        wall_elapsed: Callable[[], float],
        agent_time: Callable[[], float],
        environment_overhead: Callable[[float], None],
        monotonic: Callable[[], float] = time.monotonic,
        model_calls: Callable[[], int] | None = None,
    ) -> None:
        """Attach Python diagnostics without changing VScript ``life_time``."""
        self._wall_elapsed_source = wall_elapsed
        self._agent_time_source = agent_time
        self._environment_overhead_sink = environment_overhead
        self._monotonic = monotonic
        self._model_calls_source = model_calls

    def prepare(
        self,
        *,
        python_time_limit_seconds: float,
        run_id: str | None = None,
    ) -> BenchmarkRecord:
        """Synchronize the map and bootstrap PBench without a VScript timer."""
        map_id, source_map_id = map_identity_from_yaml(self.config.map_yaml)
        self.completed = False
        self.completion_reason = None
        self.completion_game_time = None
        self.completion_agent_time = None
        self._terminal_confirmed = False
        self._observation_console = ConsoleStreamParser()
        run_id_kwargs = {} if run_id is None else {"run_id": run_id}
        self.record = BenchmarkRecord(
            map_id=map_id,
            source_map_id=source_map_id,
            time_limit_seconds=python_time_limit_seconds,
            map_spec_path=self.config.map_yaml,
            termination_protocol=1,
            **run_id_kwargs,
        )
        self.lifecycle = self._lifecycle_factory(self.record)
        initial_event_index = len(self.record.current_life.events)
        self._reset_lifecycle_inputs()
        self.lifecycle.prepare_initial_session(
            self.runtime.console,
            source_map_id=source_map_id,
            map_timeout=self.config.map_load_timeout_seconds,
            poll=self.config.map_load_poll_seconds,
            post_wait=self.config.map_post_wait_seconds,
            init_timeout=self.config.init_timeout_seconds,
            setup_player_death=self.config.setup_player_death,
            time_limit_seconds=None,
        )
        self.runtime.setpause()
        self._reset_lifecycle_inputs()
        self._buffer_record_events_since(initial_event_index)
        self._sync_completion_from_record()
        self._poll()
        return self.record

    def _reset_lifecycle_inputs(self) -> None:
        """Start a world with neutral physical and engine input state.

        Keyboard releases alone do not clear movement latched by console
        commands. Keep this hard reset at lifecycle boundaries: ordinary
        action releases must preserve the agent's persistent crouch mode.
        """
        release = getattr(self.action_executor, "release_all_inputs", None)
        if release is not None:
            release()
        self.runtime.console.command(
            "-forward; -back; -moveleft; -moveright; "
            "-jump; -duck; -use; -attack; -attack2; -zoom"
        )

    def _buffer_record_events_since(self, event_index: int) -> None:
        """Expose events consumed by a readiness wait in the next observation."""
        record, _ = self._require_prepared()
        for index, event in enumerate(record.current_life.events[event_index:], event_index):
            self._annotate_event(event)
            record.annotate_event(record.current_life_id, index, event)
            self._events.append(dict(event))

    def _sync_completion_from_record(self) -> None:
        """Include completion signals consumed by the readiness barrier."""
        record, _ = self._require_prepared()
        for event in record.current_life.events:
            self._annotate_event(event)
            self._check_completion(event)

    def _check_completion(self, event: dict[str, Any]) -> None:
        """Latch the first completion signal and its budget attribution."""
        if self.completed:
            return
        record, _ = self._require_prepared()
        reason = record.completion_reason(event)
        if reason is None:
            return
        self.completed = True
        self.completion_reason = reason
        self.completion_game_time = self._number_or_none(event.get("game_time"))
        self.completion_agent_time = self._number_or_none(
            event.get("agent_time_before_event")
        )

    def _require_prepared(self) -> tuple[BenchmarkRecord, BenchmarkLifecycle]:
        if self.record is None or self.lifecycle is None:
            raise RuntimeError("PortalBenchEnv.prepare() must be called first")
        return self.record, self.lifecycle

    def _collect_events(self) -> bool:
        """Collect and apply new console events; return whether the player died."""
        record, _ = self._require_prepared()
        console_text = self.runtime.console.poll_raw_text()
        if console_text:
            self._console_parts.append(self._observation_console.feed(console_text).consumed_text)
        events = self.runtime.console.poll_events()

        player_died = False
        for raw_event in events:
            event = dict(raw_event)
            if event.get("event_type") == "execution_pose":
                if self._pose_trace is not None:
                    self._pose_trace.accept(event)
                # This is execution telemetry, never an anonymous game event,
                # a scoring event or a source of seen-object identities.
                continue
            self._annotate_event(event)
            self._events.append(event)
            applied = record.apply_event(event)
            self._events.extend(dict(item) for item in applied.get("derived_events", ()))
            self._check_completion(event)
            player_died = player_died or applied.get("event_type") == "player_death"

        return player_died

    @staticmethod
    def _number_or_none(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            return None if value is None else float(value)
        except (TypeError, ValueError):
            return None

    def _annotate_event(self, event: dict[str, Any]) -> None:
        """Add Python diagnostics while preserving VScript event timestamps."""
        event.setdefault("completed_model_calls", 0 if self._model_calls_source is None
                         else self._model_calls_source())
        life_time = self._number_or_none(event.get("life_time"))
        if life_time is not None:
            self._latest_life_time = max(self._latest_life_time, life_time)
            record, _ = self._require_prepared()
            event.setdefault(
                "game_time",
                record.total_finished_play_time() + life_time,
            )
        event.setdefault(
            "wall_elapsed_at_receive",
            (
                0.0
                if self._wall_elapsed_source is None
                else max(0.0, self._wall_elapsed_source())
            ),
        )
        event.setdefault(
            "agent_time_before_event",
            (
                0.0
                if self._agent_time_source is None
                else max(0.0, self._agent_time_source())
            ),
        )

    def _restore_after_death(self) -> None:
        """Restore the active benchmark run after a player death."""
        record, lifecycle = self._require_prepared()
        initial_event_index = len(record.current_life.events)
        started = self._monotonic()
        try:
            self._reset_lifecycle_inputs()
            lifecycle.restore_after_player_death(
                self.runtime.console,
                respawn_wait=0.0,
                load_timeout=self.config.map_load_timeout_seconds,
                load_poll=self.config.map_load_poll_seconds,
                mapspawn_event_type="mapspawn_ready",
                setup_player_death=self.config.setup_player_death,
                init_timeout=self.config.init_timeout_seconds,
                init_poll=self.config.map_load_poll_seconds,
                time_limit_seconds=None,
            )
        finally:
            if self._environment_overhead_sink is not None:
                self._environment_overhead_sink(
                    max(0.0, self._monotonic() - started)
                )
        self._latest_life_time = 0.0
        self.runtime.setpause()
        self._reset_lifecycle_inputs()
        self._buffer_record_events_since(initial_event_index)
        self._sync_completion_from_record()

    def _poll(self) -> None:
        if self._collect_events() and not self.completed:
            self._restore_after_death()
        if self.completed:
            self.settle_completion()

    def check_termination(self) -> None:
        """Drain already-produced terminal events before classifying a timeout."""
        self._collect_events()
        if self.completed:
            self.settle_completion()

    def settle_completion(self) -> None:
        """Confirm a cached terminal snapshot, with no additional simulation."""
        record, _ = self._require_prepared()
        if not self.completed or record.termination_protocol != 1 or self._terminal_confirmed:
            return
        started = self._monotonic()
        try:
            # command() is a FIFO reader barrier: the snapshot and all preceding
            # progress frames have been parsed before its acknowledgement.
            snapshot_json = self.runtime.console.command(
                "script printl(PBench.Completion.SnapshotJson())", timeout=2.0)
            self._collect_events()
            terminal = record.terminal_event
            recovered = terminal is None
            if recovered:
                # The immutable game-thread cache is also a readback channel.
                # A missing asynchronous event must not discard a valid cached
                # snapshot; an absent or invalid cache remains a hard failure.
                terminal = json.loads(snapshot_json)
                if not isinstance(terminal, dict) or terminal.get("event_type") != "task_terminal":
                    raise RuntimeError("missing or invalid cached terminal snapshot")
                terminal["game_time"] = (record.total_finished_play_time()
                                         + float(terminal["life_time"]))
            if (terminal is None or terminal.get("protocol") != 1
                    or terminal.get("map_id") != record.map_id
                    or terminal.get("reason") != self.completion_reason
                    or terminal.get("settlement_error")
                    or not math.isclose(float(terminal.get("game_time", -1)),
                                        self.completion_game_time, rel_tol=1e-5, abs_tol=1e-4)):
                raise RuntimeError("missing, mismatched or failed terminal snapshot")
            if recovered:
                terminal["recovered_from"] = "completion_snapshot"
                self._annotate_event(terminal)
                record.apply_event(terminal)
                self._events.append(dict(terminal))
            self._terminal_confirmed = True
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            record.termination_error = f"terminal_settlement_failed: {type(exc).__name__}: {exc}"
            raise RuntimeError(record.termination_error) from exc
        finally:
            if self._environment_overhead_sink is not None:
                self._environment_overhead_sink(max(0.0, self._monotonic() - started))

    def observe(
        self,
        *,
        agent_step: int,
        env_step: int,
        elapsed_seconds: float,
        remaining_seconds: float,
        game_time_seconds: float,
    ) -> AgentObservation:
        """Poll environment state and prepare the configured observation."""
        record, _ = self._require_prepared()
        # Seen must be evaluated on the same paused pose the delivered frame
        # captures, before polling so this observation carries its sightings.
        self.runtime.console.command("script PBench.Seen.Tick()")
        self._poll()
        options = self.config.observation
        life_events = record.current_life.events
        observation = AgentObservation(
            image=self.runtime.capture_rgb(),
            agent_step=agent_step,
            env_step=env_step,
            elapsed_seconds=elapsed_seconds,
            remaining_seconds=remaining_seconds,
            game_time_seconds=game_time_seconds,
            console_delta="".join(self._console_parts) if options.console else "",
            new_events=(
                tuple(
                    dict(event) for event in self._events
                    if public_events((event,))
                )
                if options.event_feedback else ()
            ),
            seen_objects=record.seen_across_lives if options.seen else (),
            predicate_history=(
                tuple(
                    event
                    for event in life_events
                    if event.get("event_type") == "predicate"
                )
                if options.predicates
                else ()
            ),
            progress_history=(
                tuple(
                    event
                    for event in life_events
                    if event.get("event_type") == "progress"
                )
                if options.progress
                else ()
            ),
            life_id=record.current_life_id,
        )
        self._console_parts.clear()
        self._events.clear()
        return observation

    def refresh_portal_truth(self) -> None:
        """Sample one VScript-owned detector batch before capture (fail-soft).

        The batch runs concurrently while the game simulates. It is a recent
        sample, not a promise of tick-identical state with the later RGB frame.
        Python transports results only; VScript owns all portal state.
        """
        controller = getattr(self.action_executor, "controller", None)
        if controller is None:
            return
        if self._portal_snapshot_client is None:
            from pbench.control.grounded_control.portal_snapshot import PortalSnapshotClient
            self._portal_snapshot_client = PortalSnapshotClient(controller)
        try:
            self.runtime.resume()
            try:
                self._portal_snapshot_client.refresh()
            finally:
                self.runtime.setpause()
        except Exception as exc:  # noqa: BLE001 - observation can expose unknown state
            self.portal_truth_errors.append(f"snapshot: {exc!r}")

    def step(self, action, *, remaining_seconds: float | None = None,
             resolved=None) -> Any:
        """Execute one action, pause Portal again, and collect resulting state."""
        self._require_prepared()
        from pbench.control import ControlResult
        self.last_action_timing = None

        try:
            validate = getattr(self.action_executor, "validate", None)
            if validate is not None:
                action = validate(action)
            if remaining_seconds is not None and (
                isinstance(remaining_seconds, bool)
                or not math.isfinite(remaining_seconds) or remaining_seconds <= 0
            ):
                raise ValueError("action time budget exhausted or invalid")
        except (TypeError, ValueError) as exc:
            return ControlResult(False, f"invalid action: {exc}", rejected=True)
        if self.completed:
            return ControlResult(False, "task already completed", rejected=True)

        life_before = self.record.current_life_id
        self._begin_traced_action()
        if self.completed:
            self._end_traced_action()
            return ControlResult(False, "task already completed", rejected=True)

        player_died = False
        last_poll = -math.inf

        def should_abort():
            nonlocal player_died, last_poll
            now = self._monotonic()
            if now - last_poll < 0.05:
                return None
            last_poll = now
            event_start = len(self._events)
            player_died = self._collect_events() or player_died
            if self.completed:
                return "task completed"
            if player_died:
                return "player died"
            if any(event.get("event_type") == "mapspawn_ready"
                   for event in self._events[event_start:]):
                return "map changed"
            return None

        try:
            self.runtime.resume()
            kwargs = {"should_abort": should_abort}
            result = self.action_executor.execute(
                action,
                remaining_seconds=remaining_seconds,
                resolved=resolved,
                **kwargs,
            )
        finally:
            try:
                self.runtime.setpause()
            finally:
                release = getattr(self.action_executor, "release_inputs", None)
                if release is not None:
                    release()
                player_died = self._end_traced_action() or player_died
        if player_died and not self.completed:
            self._restore_after_death()
        self._poll()
        if self.record.current_life_id != life_before:
            # A death may be noticed only at the final poll (e.g. during wait).
            # Never execute the tail of this action list in the reloaded world.
            return ControlResult(False, "player died", requires_observation=True)
        return result

    def game_time_seconds(self, *, refresh: bool = True) -> float:
        """Return global VScript gameplay time across all completed lives."""
        record, lifecycle = self._require_prepared()
        if record.terminal_event is not None:
            return float(record.terminal_event["game_time"])
        if refresh:
            try:
                timing = lifecycle.read_session_time(self.runtime.console)
            except (AttributeError, RuntimeError, OSError, ValueError):
                timing = None
            if timing is not None:
                self._latest_life_time = max(
                    self._latest_life_time,
                    max(0.0, float(timing.get("life_time", 0.0))),
                )
        return record.total_finished_play_time() + self._latest_life_time

    def completion_budget_seconds(self, *, count_agent_time: bool) -> float | None:
        if self.completion_game_time is None:
            return None
        total = self.completion_game_time
        if count_agent_time:
            total += self.completion_agent_time or 0.0
        return total

    def finish(self, elapsed_seconds: float, output_path: str | Path) -> Path:
        """Close timing in Python and persist the benchmark record."""
        record, _ = self._require_prepared()
        if self.completed and record.termination_protocol == 1:
            self.settle_completion()
            terminal = record.terminal_event
            record.end_current_life(terminal["life_time"], append_next=False,
                                    effort_end=terminal.get("effort"))
            path = Path(output_path)
            record.save_json(path)
            return path
        try:
            timing = self.lifecycle.finalize_current_life(self.runtime.console)
            self._latest_life_time = max(self._latest_life_time, timing["life_time"])
        except (AttributeError, RuntimeError, OSError, ValueError):
            # Save the partial record with missing effort, never substitute a milestone.
            self.game_time_seconds(refresh=True)
        record.end_current_life(
            self._latest_life_time,
            append_next=False,
        )
        path = Path(output_path)
        record.save_json(path)
        return path
