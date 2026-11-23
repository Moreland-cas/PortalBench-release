"""Batch-local dispatch policy; model recovery belongs to the harness.

No response/error counters live here. In particular, token truncation and
malformed output handled as skip_decision must never become a suite stop.
"""
from __future__ import annotations

from typing import Any


class RunIntegrityError(ValueError):
    """A frozen condition or execution identity no longer matches its record."""


_SHARED_SERVICE_ERRORS = frozenset({
    "authentication_or_permission", "billing", "request_configuration",
})


def dispatch_stop_reason(entry: dict[str, Any]) -> str | None:
    """Return a reason to drain this invocation, never to kill another batch.

    Terminal map/worker/setup errors and exhausted transient service/refusal
    recovery are map-local. An explicit integrity failure, internal bookkeeping
    failure, or permanent shared API error closes dispatch; active maps finish.
    """
    if entry.get("persistence_error"):
        return f"result persistence failed: {entry['persistence_error']}"
    if entry.get("failure_scope") == "batch":
        return entry.get("error") or "execution integrity failed"
    if entry.get("status") == "internal_error":
        return entry.get("error") or "internal execution failure"
    category = entry.get("error_category")
    if entry.get("status") == "model_service_error" and category in _SHARED_SERVICE_ERRORS:
        return f"shared model service failure: {category}"
    return None
