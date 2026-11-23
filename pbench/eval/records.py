from __future__ import annotations

"""Normalized session event records used by evaluation loaders."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EventRecord:
    """One stored event with both life-relative and global time fields."""

    life_id: int
    event_idx: int
    event_type: str
    life_time: float | None
    global_time: float | None
    event: dict[str, Any]


@dataclass(frozen=True)
class LifeRecord:
    """One life segment from ``events.json`` plus derived timing offsets."""

    life_id: int
    time_start: float | None
    time_end: float | None
    global_start: float
    events: tuple[EventRecord, ...]
    seen: tuple[str, ...]
    effort_end: dict[str, Any] | None = None


@dataclass(frozen=True)
class SessionRecord:
    """Normalized representation of ``events.json`` used by metrics."""

    path: Path
    run_id: str
    map_id: str
    map_spec_path: Path | None
    time_limit_seconds: float
    created_time: str | None
    lives: tuple[LifeRecord, ...]
    raw: dict[str, Any]
