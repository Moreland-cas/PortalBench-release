"""One execution round's private telemetry, separated from gameplay events."""
from __future__ import annotations

import math
import uuid


def _number(value) -> float | None:
    return (float(value) if type(value) in (int, float)
            and math.isfinite(value) and value >= 0 else None)


def _pose(raw) -> dict[str, list[float]] | None:
    if not isinstance(raw, dict):
        return None
    pose = {}
    for field in ("position", "forward", "up"):
        vec = raw.get(field)
        if (not isinstance(vec, (list, tuple)) or len(vec) != 3
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in vec)):
            return None
        pose[field] = [round(v, 3 if field == "position" else 6) for v in vec]
    f, u = raw["forward"], raw["up"]
    pose["left"] = [round(v, 6) for v in (
        u[1]*f[2] - u[2]*f[1], u[2]*f[0] - u[0]*f[2], u[0]*f[1] - u[1]*f[0])]
    return pose


class ExecutionPoseTrace:
    """Actual engine samples and boundary times; no interpolation or history replay."""

    def __init__(self, *, capture_pose: bool):
        self.round_id = uuid.uuid4().hex
        self.capture_pose = capture_pose
        self.action_index = -1
        self.timings: dict[int, dict] = {}
        self.samples: list[dict] = []
        self._offsets: dict[int, float] = {}
        self._seen = set()
        self._action_life: int | None = None

    def begin_action(self, life_id: int, game_time_offset: float) -> int:
        self.action_index += 1
        self._action_life = life_id
        self._offsets[life_id] = game_time_offset
        return self.action_index

    def accept(self, event: dict) -> None:
        if event.get("round_id") != self.round_id:
            return
        index, life = event.get("action_index"), event.get("life_id")
        phase, time = event.get("phase"), _number(event.get("life_time"))
        if (type(index) is not int or index != self.action_index
                or type(life) is not int or life != self._action_life
                or phase not in {"start", "sample", "end"} or time is None):
            return
        timestamp = self._offsets[life] + time
        timing = self.timings.setdefault(index, {"life_id": life})
        if timestamp < timing.get("start_game_time_seconds", timestamp):
            return
        if phase in {"start", "end"}:
            key = "start_game_time_seconds" if phase == "start" else "end_game_time_seconds"
            timing.setdefault(key, timestamp)
        pose = _pose(event.get("camera_pose")) if self.capture_pose else None
        if pose is None:
            return
        # Equal poses at different times convey a stationary interval. Only
        # identical time+pose samples at shared action boundaries are removed.
        key = (life, timestamp, *(tuple(pose[k]) for k in ("position", "forward", "up")))
        if key not in self._seen:
            self._seen.add(key)
            self.samples.append({"life_id": life, "game_time_seconds": timestamp,
                                 "camera_pose": pose})
