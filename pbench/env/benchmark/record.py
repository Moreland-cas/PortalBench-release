"""In-memory benchmark run record and normalized event state."""

import json
import copy
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pbench.io import atomic_write_json
from pbench.maps.core.completion import is_exit_door_pass_event
from pbench.env.benchmark.trigger_matcher import TriggerMatcher

def _event_type(raw: dict[str, Any]) -> str:
    """Return the event type from the VScript wire protocol."""
    value = raw.get("event_type")
    if value is None:
        return "unknown"
    return str(value)


CONTROL_EVENT_TYPES = {
    "mapspawn_ready",
    "pbench_ready",
    "time_is_up",
}

DEFAULT_STOP_EVENT_TYPES = ("time_is_up",)


def _created_time() -> str:
    return time.strftime("%Y-%m-%d-%H:%M:%S", time.localtime())


def _progress_id(raw: dict[str, Any]) -> str:
    value = raw.get("progress_id")
    if value is None:
        return ""
    return str(value)


@dataclass
class LifeState:
    """
    一次生命的状态。

    events 保存精简后的 VScript 事件;seen 保存当前 life 新发现的
    entity targetname,按首次看到的顺序去重。
    """
    life_id: int
    time_start: float | None = None
    time_end: float | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)
    effort_end: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "life_id": self.life_id,
            "time_start": self.time_start,
            "time_end": self.time_end,
            "events": self.events,
            "seen": self.seen,
            "effort_end": copy.deepcopy(self.effort_end),
        }


@dataclass
class BenchmarkRecord:
    """
    一次 run 的状态容器。

    顶层保存 run 信息;每条 life 单独保存自己的事件日志。
    seen_across_lives 汇总整个 run 的发现,重生时恢复到 VScript。
    death 也作为普通 event 保存在 life.events。
    """
    map_id: str
    source_map_id: str | None = None
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_time: str = field(default_factory=_created_time)
    time_limit_seconds: float = 300.0
    lives: list[LifeState] = field(default_factory=lambda: [LifeState(life_id=0)])
    map_spec: dict[str, Any] | None = None
    map_spec_path: str | Path | None = None
    count_agent_time: bool = False
    termination_protocol: int | None = None
    termination_error: str | None = None
    terminal_event: dict[str, Any] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.map_spec is not None:
            self.map_spec = copy.deepcopy(self.map_spec)

    def freeze_map_spec(self, spec: dict[str, Any]) -> None:
        """Capture the map used by this run once, including across respawns."""
        if self.map_spec is None:
            self.map_spec = copy.deepcopy(spec)

    def annotate_event(self, life_id: int, event_idx: int, values: dict[str, Any]) -> None:
        next(life for life in self.lives if life.life_id == life_id).events[event_idx].update(values)

    @property
    def current_life(self) -> LifeState:
        return self.lives[-1]

    @property
    def seen_across_lives(self) -> tuple[str, ...]:
        """Objects first observed during this run, in first-seen order."""
        return tuple(dict.fromkeys(name for life in self.lives for name in life.seen))

    @property
    def current_life_id(self) -> int:
        return self.current_life.life_id

    @property
    def triggers_across_lives(self) -> tuple[tuple[str, str], ...]:
        """Interaction items already observed during this run."""
        return tuple(dict.fromkeys(
            (event["trigger_entity"], event["trigger_function"])
            for life in self.lives for event in life.events
            if event.get("event_type") == "trigger"
            and event.get("trigger_entity") and event.get("trigger_function")
        ))

    @property
    def console_map_id(self) -> str:
        return self.source_map_id or f"pbench/{self.map_id}"

    def to_dict(self) -> dict[str, Any]:
        run = {
            "run_id": self.run_id,
            "map_id": self.map_id,
            "created_time": self.created_time,
            "time_limit_seconds": float(self.time_limit_seconds),
            "count_agent_time": self.count_agent_time,
        }
        if self.termination_protocol is not None:
            run["termination_protocol"] = self.termination_protocol
        if self.termination_error is not None:
            run["termination_error"] = self.termination_error
        return {
            "schema_version": 4,
            "run": run,
            "lives": [life.to_dict() for life in self.lives],
        }

    def save_json(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Maps stay in the repository; persist only the session and its map ID.
        atomic_write_json(path, self.to_dict())

    def start_life(self, start_time: float | None = None):
        """
        设置当前 life 的时间零点。

        start_time 使用 VScript 输出的 life_time;新协议下 life_time 已经是
        life-relative time,Python 不再二次换算 event 时间。
        """
        life = self.current_life
        life.time_start = None if start_time is None else float(start_time)
        life.time_end = None

    def end_current_life(
        self,
        end_time: float | None = None,
        append_next: bool = True,
        effort_end: dict[str, Any] | None = None,
    ):
        if effort_end is not None:
            self.current_life.effort_end = copy.deepcopy(effort_end)
        self._end_current_life(end_time, append_next)

    def _end_current_life(self, end_time: float | None, append_next: bool) -> None:
        life = self.current_life
        if end_time is not None:
            life.time_end = float(end_time)

        if not append_next:
            return

        self.lives.append(LifeState(life_id=life.life_id + 1))

    def apply_events(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply a batch of raw VScript events to the current session state."""
        applied = []
        for event in events:
            applied.append(self.apply_event(event))
        return applied

    def apply_event(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Record one raw VScript event and update life/index bookkeeping."""
        if _event_type(raw) == "trigger":
            raise ValueError("raw trigger events are unsupported; derive them from events")
        completed = self.triggers_across_lives
        applied = self._apply_event(raw)
        derived_events = ()
        if not applied.get("ignored") and not applied["event"].get("post_terminal"):
            derived_events = TriggerMatcher(self.map_spec).match(
                applied["event"], completed=completed
            )
            for event in derived_events:
                self._apply_event(event)
        applied["derived_events"] = derived_events
        return applied

    def _apply_event(self, raw: dict[str, Any]) -> dict[str, Any]:
        event_type = _event_type(raw)

        if event_type in DEFAULT_STOP_EVENT_TYPES:
            life = self.current_life
            event_idx = len(life.events)
            event = self._stored_event(raw)
            life.events.append(event)
            return {
                "event_type": event_type,
                "detail": self._event_detail(event),
                "life_time": event.get("life_time"),
                "life_id": life.life_id,
                "event_idx": event_idx,
                "event": event,
                "control": True,
                "raw": raw,
            }

        if event_type in CONTROL_EVENT_TYPES:
            return {
                "event_type": event_type,
                "detail": self._event_detail(raw),
                "life_time": raw.get("life_time"),
                "life_id": self.current_life.life_id,
                "event_idx": None,
                "event": raw,
                "ignored": True,
                "raw": raw,
            }

        life = self.current_life
        event_idx = len(life.events)
        event = self._stored_event(raw)
        if self.terminal_event is not None:
            event["post_terminal"] = True
        life.events.append(event)

        applied = {
            "event_type": event_type,
            "detail": self._event_detail(event),
            "life_time": event.get("life_time"),
            "life_id": life.life_id,
            "event_idx": event_idx,
            "event": event,
            "ended_life": False,
            "new_life_id": None,
            "raw": raw,
        }

        if event.get("post_terminal"):
            return applied
        if event_type == "task_terminal":
            self.terminal_event = event
        elif event_type == "seen":
            self._append_seen(life, event.get("seen_entity", ""))
        elif event_type == "player_death":
            if isinstance(raw.get("effort"), dict):
                life.effort_end = copy.deepcopy(raw["effort"])
            self._end_current_life(raw.get("life_time"), True)
            applied["ended_life"] = True
            applied["new_life_id"] = self.current_life.life_id

        return applied

    def final_progress_id(self) -> str | None:
        """Return the id/index of the last progress milestone for this map."""

        progress = (self.map_spec or {}).get("progress", [])
        if not progress:
            return None
        last = progress[-1]
        if not isinstance(last, dict):
            return None
        value = last.get("id", last.get("index"))
        if value is None:
            return None
        return str(value)

    def is_final_progress_event(self, raw: dict[str, Any]) -> bool:
        """Return whether ``raw`` is this map's final progress event."""

        final_id = self.final_progress_id()
        last = ((self.map_spec or {}).get("progress") or [{}])[-1]
        return (
            final_id is not None
            and _event_type(raw) == "progress"
            and _progress_id(raw) in {final_id, str(last.get("index"))}
        )

    def is_stop_event(
        self,
        raw: dict[str, Any],
        *,
        stop_event_types: tuple[str, ...] = DEFAULT_STOP_EVENT_TYPES,
    ) -> bool:
        event_type = _event_type(raw)
        return event_type in stop_event_types or self.completion_reason(raw) is not None

    def completion_reason(self, raw: dict[str, Any]) -> str | None:
        """Identify either independent successful map-termination signal."""
        if self.is_final_progress_event(raw):
            return "progress"
        if is_exit_door_pass_event(raw, self.map_spec):
            return "exit_door"
        return None

    def _append_seen(self, life: LifeState, targetname: str):
        if targetname and targetname not in life.seen:
            life.seen.append(targetname)

    def _stored_event(self, raw: dict[str, Any]) -> dict[str, Any]:
        return dict(raw)

    def _event_detail(self, event: dict[str, Any]) -> str:
        for key in (
            "seen_entity",
            "progress_id",
            "trigger_function",
            "predicate_name",
            "event_type",
        ):
            value = event.get(key)
            if value is not None:
                return str(value)
        return ""

    def total_finished_play_time(self) -> float:
        total = 0.0
        for life in self.lives:
            if life.time_end is not None:
                total += float(life.time_end)
        return total




__all__ = ["LifeState", "BenchmarkRecord"]
