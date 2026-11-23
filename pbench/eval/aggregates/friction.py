from __future__ import annotations

"""Cross-run aggregation for protocol friction (output-format quality).

Three layers are reported separately because they fail at different
stages and mean different things:

1. Envelope validity — did the decision parse against the action schema
   at all (``agent_action.parse_error``)?  This is the pure
   "can the model emit the protocol format" number.
2. Grounding validity — did each requested action reference an object
   that permits it (``action_result.result[].rejected``)?
3. Execution outcome — completed/error feedback for accepted actions.
   This is task difficulty, not friction; it is reported only so layer 2
   is not misread ("valid but failing" vs "invalid").

Skipped actions (the tail dropped after the first failure) are counted
from the gap between requested and recorded actions.
"""

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from pbench.eval.runlog import RunLog

MAX_BUCKET_SAMPLE = 5


def summarize_friction(logs: Sequence[RunLog]) -> dict[str, Any]:
    """Aggregate the friction layers across a suite."""

    decisions = sum(log.friction.decisions for log in logs)
    envelope_decisions = sum(log.friction.envelope_decisions
                             if log.friction.envelope_decisions is not None
                             else log.friction.decisions for log in logs)
    parse_failures = sum(log.friction.parse_failures for log in logs)
    actions_requested = sum(log.friction.actions_requested for log in logs)
    actions_recorded = sum(log.friction.actions_recorded for log in logs)
    actions_rejected = sum(log.friction.actions_rejected for log in logs)
    feedback_completed = sum(log.friction.feedback_completed for log in logs)
    feedback_error = sum(log.friction.feedback_error for log in logs)
    wasted_decisions = sum(log.friction.wasted_decisions for log in logs)
    actions_skipped = actions_requested - actions_recorded
    actions_accepted = actions_recorded - actions_rejected

    parse_buckets = Counter(
        _bucket_parse_error(message)
        for log in logs
        for message in log.friction.parse_error_messages
    )
    rejected_buckets = Counter(
        _bucket_rejected_reason(reason)
        for log in logs
        for reason in log.friction.rejected_reasons
    )

    return {
        "n": len(logs),
        "decisions": decisions,
        "envelope_decisions": envelope_decisions,
        "transport_failed_decisions": sum(log.friction.transport_failed_decisions for log in logs),
        # Layer 1: envelope validity.
        "envelope_parse_failures": parse_failures,
        "envelope_validity_rate": _rate(envelope_decisions - parse_failures, envelope_decisions),
        "parse_failure_buckets": _top_buckets(parse_buckets),
        # Layer 2: grounding validity.
        "actions_requested": actions_requested,
        "actions_rejected": actions_rejected,
        "rejected_rate": _rate(actions_rejected, actions_requested),
        "rejected_buckets": _top_buckets(rejected_buckets),
        # Skipped tails after the first failure.
        "actions_skipped": actions_skipped,
        "skipped_rate": _rate(actions_skipped, actions_requested),
        # Layer 3: execution outcome of accepted actions (context only).
        "feedback_completed": feedback_completed,
        "feedback_error": feedback_error,
        "execution_feedback_coverage_rate": _rate(feedback_completed + feedback_error, actions_accepted),
        "completed_rate": (_rate(feedback_completed, actions_accepted)
                           if feedback_completed + feedback_error == actions_accepted else None),
        "error_rate": (_rate(feedback_error, actions_accepted)
                       if feedback_completed + feedback_error == actions_accepted else None),
        # Decisions that produced no executed action at all.
        "wasted_decisions": wasted_decisions,
        "wasted_decision_rate": _rate(wasted_decisions, decisions),
    }


def _bucket_parse_error(message: str) -> str:
    text = message.strip()
    lowered = text.lower()
    if "does not contain an action" in lowered or "must be a json object" in lowered:
        return "no_action"
    if "exceeds max_actions" in lowered:
        return "batch_limit"
    if "non-empty actions list" in lowered:
        return "empty_actions"
    if "missing arguments" in lowered:
        return "missing_arguments"
    if "additional properties are not allowed" in lowered:
        return "extra_fields"
    if "unsupported action fields" in lowered or "unsupported arguments" in lowered:
        return "extra_fields"
    if "unsupported action" in lowered:
        return "unknown_action"
    if "not valid under any of the given schemas" in lowered:
        return "unknown_action"
    if "is not of type" in lowered:
        return "type_error"
    if re.search(r"(greater than the maximum|less than the minimum)", lowered):
        return "argument_range"
    return "other"


def _bucket_rejected_reason(reason: str) -> str:
    text = reason.strip()
    if "is not present in the latest segmentation" in text:
        return "label_not_in_view"
    if "prop_class" in text:
        return "prop_class_mismatch"
    if "no json object in console output" in text.lower():
        return "console_error"
    return "other"


def _top_buckets(counter: Counter[str]) -> dict[str, int]:
    return dict(counter.most_common(MAX_BUCKET_SAMPLE))


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator
