"""Centralized wall, agent, environment, and budget accounting."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Callable


@dataclass
class RunClock:
    """Account for one experiment without redefining VScript game time."""

    time_limit_seconds: float
    count_agent_time: bool = False
    monotonic: Callable[[], float] = time.monotonic
    started_at: float | None = None
    agent_time_seconds: float = 0.0
    model_inference_seconds: float = 0.0
    environment_overhead_seconds: float = 0.0
    _agent_started_at: float | None = None

    def start(self) -> None:
        if self.started_at is not None:
            raise RuntimeError("RunClock.start() may only be called once")
        self.started_at = self.monotonic()

    def wall_elapsed_seconds(self) -> float:
        if self.started_at is None:
            return 0.0
        return max(0.0, self.monotonic() - self.started_at)

    def begin_agent_decision(self) -> None:
        if self._agent_started_at is None:
            self._agent_started_at = self.monotonic()

    def current_agent_time_seconds(self) -> float:
        live = (
            max(0.0, self.monotonic() - self._agent_started_at)
            if self._agent_started_at is not None
            else 0.0
        )
        return self.agent_time_seconds + live

    def finish_agent_decision(self) -> float:
        if self._agent_started_at is None:
            return 0.0
        duration = max(0.0, self.monotonic() - self._agent_started_at)
        self.agent_time_seconds += duration
        self._agent_started_at = None
        return duration

    def add_model_inference(self, seconds: float) -> None:
        self.model_inference_seconds += max(0.0, float(seconds))

    def add_environment_overhead(self, seconds: float) -> None:
        self.environment_overhead_seconds += max(0.0, float(seconds))

    def budget_elapsed_seconds(self, game_time_seconds: float) -> float:
        elapsed = max(0.0, float(game_time_seconds))
        if self.count_agent_time:
            elapsed += self.current_agent_time_seconds()
        return elapsed

    def remaining_seconds(self, game_time_seconds: float) -> float:
        return max(
            0.0,
            self.time_limit_seconds - self.budget_elapsed_seconds(game_time_seconds),
        )


__all__ = ["RunClock"]
