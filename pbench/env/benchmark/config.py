"""Configuration for the agent-facing PortalBench environment."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pbench.env.benchmark.observation import ObservationConfig


@dataclass(frozen=True)
class PortalBenchEnvConfig:
    """Map bootstrap and agent-observation configuration."""

    map_yaml: Path
    map_load_timeout_seconds: float = 60.0
    map_load_poll_seconds: float = 0.05
    map_post_wait_seconds: float = 5.0
    init_timeout_seconds: float = 60.0
    setup_player_death: bool = True
    observation: ObservationConfig = field(default_factory=ObservationConfig)


__all__ = ["PortalBenchEnvConfig"]
