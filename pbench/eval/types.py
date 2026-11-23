from __future__ import annotations

"""Shared evaluation context and result structures."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pbench.eval.records import SessionRecord


@dataclass
class EvalContext:
    """All preprocessed inputs shared by metric functions.

    ``map_spec`` is the normalized YAML map spec selected by
    ``session.map_id``.
    """

    session: SessionRecord
    time_limit_seconds: float
    map_spec: dict[str, Any] | None = None
    map_spec_source: str = "explicit"


@dataclass(frozen=True)
class MetricResult:
    """Result for one metric family or scalar metric.

    ``values`` contains per-run metrics, usually scalar scores/counts/times.
    ``metadata`` contains stable run context needed by aggregation, such as
    denominators or configured limits.  ``series`` contains structured
    intermediate outputs such as curves.

    ``diagnostics`` is reserved for debugging payloads that should not be
    aggregated directly.
    """

    name: str
    values: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)
    series: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunEvaluation:
    """Final evaluation output for one run."""

    run_id: str
    map_id: str
    session_path: Path
    records: dict[str, Any] = field(default_factory=dict)
