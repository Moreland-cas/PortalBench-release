"""Harness-neutral boundary: environment observation in, action list out."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from pbench.env.benchmark.actions import ActionBatch
from pbench.env.benchmark.observation import AgentObservation
from pbench.env.benchmark.task import DEFAULT_GOAL


@dataclass(frozen=True)
class HarnessConfig:
    method: str
    goal: str = DEFAULT_GOAL
    settings: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HarnessResult:
    """One submitted interaction, with optional evaluator-only diagnostics.

    Only ``actions`` is executed by the environment. Memory, chain-of-thought,
    and model messages are not part of the environment action contract.
    ``None`` represents a rejected submission and still consumes an interaction.
    """

    actions: ActionBatch | None
    error: str = ""
    events: tuple[Mapping[str, Any], ...] = ()
    metrics: Mapping[str, Any] = field(default_factory=dict)


class Harness(Protocol):
    def __call__(self, observation: AgentObservation) -> HarnessResult:
        """Produce one submission using any internal inference strategy."""
        ...
