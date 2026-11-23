"""Separate scored execution costs from operational retry overhead."""
from __future__ import annotations

from typing import Any


def cost_breakdown(groups: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Summarize disjoint attempt groups without guessing unknown charges.

    Benchmark includes valid failures as well as successes. Pending attempts
    have not yet been selected or discarded and are not retry overhead.
    """
    fields = ('attempts', 'calls', 'reported_cost_usd',
              'failed_attempts_with_unknown_usage', 'missing_cost_usage_calls',
              'incomplete_traces', 'missing_logs')

    def summarize(usage):
        result = {key: usage[key] for key in fields}
        known = not any(result[key] for key in fields[3:])
        result['cost_usd_total'] = result['reported_cost_usd'] if known else None
        return result

    result = {name: summarize(usage) for name, usage in groups.items()}
    result['actual_spend'] = summarize({key: sum(group[key] for group in groups.values())
                                       for key in fields})
    return result
