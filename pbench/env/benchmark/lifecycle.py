"""Core Portal/VScript session initialization and lifecycle orchestration."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml

from pbench.env.benchmark.record import BenchmarkRecord, _event_type
from pbench.env.settings import configure_game_environment
from pbench.maps.core.map_spec import load_map_spec, normalize_map_spec
from pbench.maps.core.squirrel import to_squirrel_literal


DEFAULT_MAP_SPEC_TEMPLATE = Path(__file__).resolve().parent / "session_template.yaml"


def _runtime_progress_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Return the VScript-facing subset of a normalized progress spec."""
    result: dict[str, Any] = {
        "index": spec["index"],
        "predicates": spec["predicates"],
    }
    if "id" in spec:
        result["id"] = spec["id"]
    return result


def _load_map_spec_or_template(
    map_id: str,
    *,
    path: str | Path | None = None,
) -> dict[str, Any]:
    try:
        return load_map_spec(map_id, path=path)
    except FileNotFoundError as e:
        if path is not None:
            raise
        print(
            f"[session:init] map spec not found; using template "
            f"{DEFAULT_MAP_SPEC_TEMPLATE}: {e}",
            flush=True,
        )

    with DEFAULT_MAP_SPEC_TEMPLATE.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if raw is None:
        raise ValueError(f"map spec template is empty: {DEFAULT_MAP_SPEC_TEMPLATE}")
    if not isinstance(raw, dict):
        raise TypeError(
            f"map spec template root must be a mapping: {DEFAULT_MAP_SPEC_TEMPLATE}"
        )
    raw = dict(raw)
    raw["map_id"] = map_id
    return normalize_map_spec(raw, map_id=map_id)


def _logical_map_id_from_source_map(source_map_id: str) -> str:
    source_map_id = source_map_id.strip("/")
    for prefix in ("pbench_maps/", "pbench/"):
        if source_map_id.startswith(prefix):
            return source_map_id.removeprefix(prefix).strip("/")
    return source_map_id


class BenchmarkLifecycle:
    """Coordinate map, VScript, event, and recovery lifecycle transitions."""

    def __init__(self, record: BenchmarkRecord):
        self.record = record

    def request_map_spec(
        self,
        pconsole,
        timeout: float = 5.0,
        poll: float = 0.05,
    ) -> dict[str, Any] | None:
        if self.record.map_spec is not None:
            return self.record.map_spec
        self.record.freeze_map_spec(_load_map_spec_or_template(
            self.record.map_id,
            path=self.record.map_spec_path,
        ))
        return self.record.map_spec

    def _init_options_literal(
        self,
        *,
        setup_player_death: bool,
        time_limit_seconds: float | None,
        initial_play_time_seconds: float,
    ) -> str:
        options = {
            "setup_player_death": setup_player_death,
            "terminal_snapshots": self.record.termination_protocol == 1,
            "time_limit_seconds": (
                None
                if time_limit_seconds is None
                else float(time_limit_seconds)
            ),
            "initial_play_time_seconds": float(initial_play_time_seconds),
        }
        return to_squirrel_literal(options)

    def _run_init_command(
        self,
        pconsole,
        expression: str,
        timeout: float,
        outputs: list[str],
    ):
        outputs.append(
            pconsole.command(
                f"script {expression}",
                timeout=timeout,
            )
        )

    def _register_map_spec(
        self,
        pconsole,
        map_spec: dict[str, Any],
        timeout: float,
        outputs: list[str],
    ):
        self._run_init_command(
            pconsole,
            "PBench.MapLoader.BeginSpec("
            f"{to_squirrel_literal(map_spec['map_id'])}, "
            f"{to_squirrel_literal(map_spec.get('tick_interval', 0.1))}, "
            f"{to_squirrel_literal(map_spec.get('debug', False))})",
            timeout,
            outputs,
        )

        sections = (
            ("entities", "RegisterEntityClassSpec"),
            ("geometry", "RegisterGeometrySpec"),
            ("seen", "RegisterSeenSpec"),
        )
        for section, fn_name in sections:
            for item in map_spec.get(section, []):
                self._run_init_command(
                    pconsole,
                    f"PBench.MapLoader.{fn_name}({to_squirrel_literal(item)})",
                    timeout,
                    outputs,
                )

        if map_spec.get("seen_gate") is not None:
            self._run_init_command(
                pconsole,
                "PBench.MapLoader.RegisterSeenGateSpec("
                f"{to_squirrel_literal(map_spec['seen_gate'])})",
                timeout,
                outputs,
            )

        for item in map_spec.get("progress", []):
            self._run_init_command(
                pconsole,
                "PBench.MapLoader.RegisterProgressSpec("
                f"{to_squirrel_literal(_runtime_progress_spec(item))})",
                timeout,
                outputs,
            )

        self._run_init_command(
            pconsole,
            "PBench.MapLoader.FinishSpec()",
            timeout,
            outputs,
        )

    def init_pbench(
        self,
        pconsole,
        timeout: float = 10.0,
        poll: float = 0.05,
        setup_player_death: bool = True,
        start_life: bool = False,
        apply_events: bool = True,
        time_limit_seconds: float | None = 300.0,
        initial_play_time_seconds: float = 0.0,
    ) -> dict[str, Any]:
        start = time.time()
        if time_limit_seconds is not None:
            self.record.time_limit_seconds = float(time_limit_seconds)
        pconsole.poll_events()
        print(f"[session:init] map={self.record.map_id}", flush=True)
        map_spec = self.request_map_spec(pconsole)
        self.record.freeze_map_spec(map_spec)
        configure_game_environment(pconsole, timeout=timeout)
        bootstrap_output = pconsole.command(
            "script_execute pbench/bootstrap",
            timeout=timeout,
        )

        options_arg = self._init_options_literal(
            setup_player_death=setup_player_death,
            time_limit_seconds=time_limit_seconds,
            initial_play_time_seconds=initial_play_time_seconds,
        )
        init_outputs = []
        self._run_init_command(
            pconsole,
            "PBench.Bootstrap.InitBase("
            f"{to_squirrel_literal(self.record.map_id)}, {options_arg})",
            timeout,
            init_outputs,
        )

        self._register_map_spec(
            pconsole,
            map_spec,
            timeout,
            init_outputs,
        )

        # Restore after registration resets Done, but before the first
        # observation-time seen scan.
        for targetname in self.record.seen_across_lives:
            self._run_init_command(
                pconsole,
                f"PBench.Seen.RestoreDone({to_squirrel_literal(targetname)})",
                timeout,
                init_outputs,
            )

        self._run_init_command(
            pconsole,
            "PBench.Bootstrap.FinishInit()",
            timeout,
            init_outputs,
        )
        init_output = "\n".join(output.strip() for output in init_outputs if output)

        try:
            event = self.wait_for_event_type(
                pconsole,
                event_type="pbench_ready",
                timeout=timeout,
                poll=poll,
                apply_events=apply_events,
            )
        except TimeoutError as e:
            raw_text = pconsole.poll_raw_text()
            details = {
                "bootstrap_output": bootstrap_output.strip(),
                "init_output": init_output.strip(),
                "recent_console": raw_text.strip(),
            }
            raise TimeoutError(
                f"{e}; init command details: "
                f"{json.dumps(details, ensure_ascii=False)}"
            ) from e

        tick_count = event.get("tick_count")
        if (
            event.get("player_view_ready") is not True
            or event.get("tick_loop_started") is not True
            or not isinstance(tick_count, (int, float))
            or isinstance(tick_count, bool)
            or tick_count < 1
        ):
            raise RuntimeError(
                "invalid pbench_ready event; expected PlayerView ready, "
                "a completed runtime tick, and a running tick loop: "
                f"{json.dumps(event, ensure_ascii=False)}"
            )

        if start_life:
            # The VScript life timer starts immediately before the initial
            # tick.  pbench_ready is emitted after that tick, so its timestamp
            # is not the life origin.
            self.record.start_life(0.0)

        elapsed = time.time() - start
        print(
            f"[session:init] ready after {elapsed:.3f}s: "
            f"{json.dumps(event, ensure_ascii=False)}",
            flush=True,
        )
        return event

    def prepare_initial_session(
        self,
        pconsole,
        *,
        source_map_id: str,
        map_timeout: float,
        poll: float,
        post_wait: float,
        init_timeout: float,
        setup_player_death: bool,
        time_limit_seconds: float | None,
    ) -> dict[str, Any]:
        """Load one map and return only after its runtime is observation-ready."""
        self.run_transition(
            pconsole,
            f"map {source_map_id}",
            timeout=map_timeout,
            poll=poll,
            post_wait=post_wait,
            apply_events=False,
        )
        return self.init_pbench(
            pconsole,
            timeout=init_timeout,
            poll=poll,
            setup_player_death=setup_player_death,
            start_life=True,
            time_limit_seconds=time_limit_seconds,
        )

    def run_transition(
        self,
        pconsole,
        command: str,
        event_type: str = "mapspawn_ready",
        timeout: float = 20.0,
        poll: float = 0.05,
        post_wait: float = 5.0,
        apply_events: bool = False,
        clear_before_send: bool = True,
        disable_autosave: bool = True,
    ) -> dict[str, Any]:
        start = time.time()
        if clear_before_send:
            self.drain_console(pconsole)
        if disable_autosave:
            configure_game_environment(pconsole, timeout=min(timeout, 5.0))
        print(f"[session:transition] send: {command}", flush=True)
        pconsole.send(command)
        try:
            event = self.wait_for_event_type(
                pconsole,
                event_type=event_type,
                timeout=timeout,
                poll=poll,
                apply_events=apply_events,
            )
        except TimeoutError as exc:
            recent_console = pconsole.poll_raw_text().strip()
            if len(recent_console) > 4000:
                recent_console = recent_console[-4000:]
            raise TimeoutError(
                f"{exc}; transition command={command!r}; "
                f"recent_console={recent_console!r}"
            ) from exc
        # mapspawn precedes the elevator arrival. All map-loading callers,
        # including manual tools, must let that animation finish first.
        if event_type == "mapspawn_ready":
            post_wait = max(5.0, post_wait)
        if post_wait > 0:
            time.sleep(post_wait)
        elapsed = time.time() - start
        print(
            f"[session:transition] ready after {elapsed:.3f}s: "
            f"{json.dumps(event, ensure_ascii=False)}",
            flush=True,
        )
        return event

    def wait_for_event_type(
        self,
        pconsole,
        event_type: str,
        timeout: float = 20.0,
        poll: float = 0.05,
        apply_events: bool = True,
    ) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            events = pconsole.poll_events()
            if apply_events:
                self.record.apply_events(events)
            for event in events:
                if _event_type(event) == event_type:
                    return event
            time.sleep(poll)
        raise TimeoutError(
            f"Timed out waiting for event type {event_type!r} within {timeout:.1f}s"
        )

    def drain_console(self, pconsole) -> list[dict[str, Any]]:
        events = pconsole.poll_events()
        pconsole.poll_raw_text()
        return events

    def read_session_time(
        self,
        pconsole,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        output = pconsole.command(
            "script printl(PBench.Runtime.SessionTimeJson())",
            timeout=timeout,
        )
        start = output.find("{")
        end = output.rfind("}")
        if start < 0 or end < start:
            raise RuntimeError(f"failed to read PBench session time: {output!r}")
        payload = json.loads(output[start : end + 1])
        consumed_play_time = payload.get("consumed_play_time", payload.get("play_time"))
        return {
            "life_time": float(payload.get("life_time", 0.0)),
            "play_time": float(consumed_play_time or payload.get("life_time", 0.0)),
            "source_time": float(payload.get("source_time", 0.0)),
            "life_started": payload.get("life_started"),
            "effort": payload.get("effort"),
        }

    def finalize_current_life(self, pconsole) -> dict[str, Any]:
        """Capture the final paused snapshot before saving or unloading the map."""
        timing = self.read_session_time(pconsole)
        # A death already sealed its old life; never put its counters in a new life.
        if timing.get("life_started") is not False:
            self.record.end_current_life(timing["life_time"], append_next=False,
                                         effort_end=timing.get("effort"))
        return timing

    def restore_after_player_death(
        self,
        pconsole,
        respawn_wait: float,
        load_timeout: float,
        load_poll: float,
        mapspawn_event_type: str,
        setup_player_death: bool,
        init_timeout: float,
        init_poll: float,
        time_limit_seconds: float | None,
    ):
        print(
            f"[session:restore] waiting {respawn_wait:.3f}s before map reload",
            flush=True,
        )
        if respawn_wait > 0:
            time.sleep(respawn_wait)

        drained = self.drain_console(pconsole)
        if drained:
            print(
                f"[session:restore] drained {len(drained)} stale events before load",
                flush=True,
            )

        self.run_transition(
            pconsole,
            f"map {self.record.console_map_id}",
            event_type=mapspawn_event_type,
            timeout=load_timeout,
            poll=load_poll,
            post_wait=5.0,
            apply_events=False,
            clear_before_send=True,
        )
        self.init_pbench(
            pconsole,
            timeout=init_timeout,
            poll=init_poll,
            setup_player_death=setup_player_death,
            start_life=True,
            apply_events=True,
            time_limit_seconds=time_limit_seconds,
            initial_play_time_seconds=(
                self.record.total_finished_play_time()
                if time_limit_seconds is not None
                else 0.0
            ),
        )
        # Do not drain events produced immediately after pbench_ready.  The
        # environment pauses next and collects them into the next observation.
        pconsole.poll_raw_text()
        print(
            f"[session:restore] ready life={self.record.current_life.life_id}",
            flush=True,
        )

