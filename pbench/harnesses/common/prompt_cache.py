"""Explicit system-prefix caching for supported OpenRouter routes."""
from collections.abc import Mapping
from urllib.parse import urlparse


def resolve_prompt_cache(value, *, base_url: str, model_name: str) -> dict | None:
    """Validate policy without silently treating malformed settings as disabled."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) - {"type", "ttl"}:
        raise ValueError("agent_model.prompt_cache must contain only type and optional ttl")
    if value.get("type") != "ephemeral":
        raise ValueError("agent_model.prompt_cache.type must be ephemeral")
    ttl = value.get("ttl", "5m")
    if ttl not in ("5m", "1h"):
        raise ValueError("agent_model.prompt_cache.ttl must be 5m or 1h")
    if urlparse(base_url).hostname != "openrouter.ai":
        raise ValueError("agent_model.prompt_cache requires the OpenRouter endpoint")
    if ttl == "1h" and not model_name.startswith("anthropic/"):
        raise ValueError("agent_model.prompt_cache.ttl=1h is supported here only for Anthropic models")
    return {"type": "ephemeral", "ttl": ttl}


def system_content(prompt: str, policy: dict | None):
    """Mark one breakpoint; never duplicate the prompt or cache changing user input."""
    if policy is None:
        return prompt
    control = {"type": "ephemeral"}
    # Omission uses the provider's standard 5-minute TTL, as in the live probes.
    if policy["ttl"] != "5m":
        control["ttl"] = policy["ttl"]
    return [{"type": "text", "text": prompt, "cache_control": control}]
