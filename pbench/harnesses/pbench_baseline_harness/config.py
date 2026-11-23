"""Configuration derivation and validation owned by the default harness."""
from dataclasses import asdict, replace
from typing import Mapping

from .memory import MemoryBudget
from .policy import PromptPolicy


def configure_harness(config, *, observation, input_settings=None):
    settings = dict(config.settings)
    if input_settings is not None:
        settings.setdefault("memory_budget", dict(input_settings.get("memory") or {}))
    memory = settings.get("memory_budget")
    if memory is None:
        memory = {}
    if not isinstance(memory, Mapping):
        raise ValueError("agent.settings.memory_budget must be a mapping")
    memory = dict(memory)
    if "enabled" in memory:
        memory["enabled"] = bool(memory["enabled"])
    settings["memory_budget"] = asdict(MemoryBudget(**memory))
    settings["prompt_policy"] = PromptPolicy.from_observation(observation)

    model = settings.get("model") or {}
    if "random" in model or str(model.get("name") or "").startswith("random"):
        from .random_policy import parse_random_settings

        parse_random_settings(model)
    return replace(config, settings=settings)
