"""One resolution path for frozen model settings, preflight and agents."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any
from pbench.harnesses.common.model_recovery import resolve_refusal_retry_policy
from pbench.harnesses.common.prompt_cache import resolve_prompt_cache
from pbench.harnesses.common.response_format import resolve_response_format

from pbench.harnesses.common.model_client import (
    DEFAULT_VLM_BASE_URL, DEFAULT_VLM_MODEL, DEFAULT_VLM_TIMEOUT_S,
    DEFAULT_VLM_CONNECT_TIMEOUT_S, DEFAULT_VLM_TOTAL_TIMEOUT_S,
    DEFAULT_VLM_REASONING_EFFORT, DEFAULT_VLM_TEMPERATURE,
    DEFAULT_VLM_MAX_RETRIES, DEFAULT_VLM_RETRY_BACKOFF_S,
)


def resolve_model_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Materialize defaults; an omitted proxy always means a direct connection."""
    model = {
        "name": DEFAULT_VLM_MODEL, "base_url": DEFAULT_VLM_BASE_URL,
        "proxy_url": None, "timeout_seconds": DEFAULT_VLM_TIMEOUT_S,
        "connect_timeout_seconds": DEFAULT_VLM_CONNECT_TIMEOUT_S,
        "total_timeout_seconds": DEFAULT_VLM_TOTAL_TIMEOUT_S,
        "reasoning_effort": DEFAULT_VLM_REASONING_EFFORT,
        "temperature": DEFAULT_VLM_TEMPERATURE, "max_tokens": None,
        "provider": None, "image_detail": None, "prompt_cache": None, "response_format": None,
        "anti_distillation": False,
        "top_p": None, "top_k": None, "presence_penalty": None,
        "retry_attempts": DEFAULT_VLM_MAX_RETRIES,
        "retry_backoff_seconds": DEFAULT_VLM_RETRY_BACKOFF_S,
        "refusal_retry": resolve_refusal_retry_policy(),
        **copy.deepcopy(dict(settings)),
    }
    model["base_url"] = model["base_url"] or DEFAULT_VLM_BASE_URL
    model["proxy_url"] = model["proxy_url"] or None
    for key in ("timeout_seconds", "connect_timeout_seconds", "total_timeout_seconds",
                "retry_backoff_seconds"):
        model[key] = float(model[key])
    model["retry_attempts"] = int(model["retry_attempts"])
    model['refusal_retry'] = resolve_refusal_retry_policy(model['refusal_retry'])
    model["prompt_cache"] = resolve_prompt_cache(
        model["prompt_cache"], base_url=model["base_url"], model_name=model["name"])
    model['response_format'] = resolve_response_format(model['response_format'])
    if not isinstance(model['anti_distillation'], bool):
        raise ValueError('agent_model.anti_distillation must be a boolean')
    return model


def model_request_kwargs(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Translate resolved YAML names to the shared client/agent interface."""
    model = resolve_model_settings(settings)
    names = {
        "model_name": "name", "api_key": "api_key", "base_url": "base_url",
        "proxy_url": "proxy_url", "timeout_s": "timeout_seconds",
        "connect_timeout_s": "connect_timeout_seconds",
        "total_timeout_s": "total_timeout_seconds",
        "reasoning_effort": "reasoning_effort", "temperature": "temperature",
        "max_tokens": "max_tokens", "max_retries": "retry_attempts",
        "retry_backoff_seconds": "retry_backoff_seconds",
        "refusal_retry": "refusal_retry",
        "provider": "provider", "image_detail": "image_detail", "prompt_cache": "prompt_cache",
        "response_format": "response_format",
        "top_p": "top_p", "top_k": "top_k", "presence_penalty": "presence_penalty",
    }
    return {argument: model.get(key) for argument, key in names.items()}
