"""Versioned refusal retry policy and bounded, credential-free diagnostics."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import math
import re


def resolve_refusal_retry_policy(value=None):
    if value is not None and not isinstance(value, Mapping):
        raise ValueError("agent_model.refusal_retry must be a mapping")
    policy = {"version": 1, "delays_seconds": [15.0, 45.0],
              "jitter_seconds": 3.0, "max_run_retries": 4, **dict(value or {})}
    if set(policy) - {"version", "delays_seconds", "jitter_seconds", "max_run_retries"}:
        raise ValueError("unknown key in agent_model.refusal_retry")
    if type(policy['version']) is not int or policy['version'] != 1:
        raise ValueError("agent_model.refusal_retry.version must be 1")
    delays = policy['delays_seconds']
    if not isinstance(delays, (list, tuple)) or len(delays) > 2 or any(
        type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in delays
    ):
        raise ValueError("refusal_retry.delays_seconds must contain at most two finite nonnegative delays")
    jitter = policy['jitter_seconds']
    if type(jitter) not in (int, float) or not math.isfinite(jitter) or jitter < 0:
        raise ValueError("refusal_retry.jitter_seconds must be finite and nonnegative")
    limit = policy['max_run_retries']
    if type(limit) is not int or not 0 <= limit <= 4:
        raise ValueError("refusal_retry.max_run_retries must be an integer from 0 to 4")
    return {**policy, 'delays_seconds': list(delays)}


@dataclass
class RefusalRetryBudget:
    """Owned by one agent/run, reset only when that agent is reset."""
    used: int = 0


class ProviderRefusalError(RuntimeError):
    """The same-request refusal policy is exhausted; do not restart the map."""
    category = "provider_refusal"

    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"Provider refusal: {reason}")


def diagnostic_value(value, *, secrets=(), depth=0):
    """Retain provider evidence without request headers, credentials or images."""
    if depth > 6:
        return '<truncated>'
    if isinstance(value, Mapping):
        return {str(k): '<redacted>' if any(word in str(k).lower() for word in
                ('authorization', 'api_key', 'apikey', 'password', 'secret', 'access_token', 'headers'))
                else diagnostic_value(v, secrets=secrets, depth=depth+1)
                for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return [diagnostic_value(v, secrets=secrets, depth=depth+1) for v in value[:40]]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, '<redacted>')
        value = re.sub(r'sk-[A-Za-z0-9_-]+|(?i:bearer)\s+[^\s"\']+', '<redacted>', value)
        value = re.sub(r'data:[^\s"\']+', '<redacted-image>', value)
        return value[:8192]
    return value if value is None or isinstance(value, (int, float, bool)) else str(value)[:1024]


def error_diagnostics(exc, progress, *, secrets=()):
    body = diagnostic_value(getattr(exc, 'body', None), secrets=secrets)
    if len(json.dumps(body)) > 16384:
        body = {'truncated_json': json.dumps(body)[:16384]}
    response = getattr(exc, 'response', None)
    headers = getattr(response, 'headers', {})
    return diagnostic_value({
        'message': str(exc), 'body': body,
        'request_id': getattr(exc, 'request_id', None) or headers.get('x-request-id'),
        'response_id': progress.get('response_id'), 'provider': progress.get('provider'),
        'model': progress.get('model'), 'finish_reason': progress.get('finish_reason'),
        'partial_text': progress.get('partial_text'),
        'partial_text_truncated': progress.get('partial_text_truncated', False),
        'usage': progress.get('usage'),
    }, secrets=secrets)
