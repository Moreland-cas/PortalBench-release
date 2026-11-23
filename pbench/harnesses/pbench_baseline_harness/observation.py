"""Internal model context, distinct from the environment observation."""
from dataclasses import dataclass, fields
from typing import Any, Mapping

from pbench.env.benchmark.observation import AgentObservation


@dataclass(frozen=True)
class ModelObservation(AgentObservation):
    memory: Mapping[str, Any] | None = None
    memory_update_feedback: Mapping[str, Any] | None = None
    memory_images: tuple[Mapping[str, Any], ...] = ()

    @classmethod
    def from_environment(cls, observation, **context):
        return cls(**{f.name: getattr(observation, f.name)
                      for f in fields(AgentObservation)}, **context)
