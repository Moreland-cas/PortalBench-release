"""Metric family registry for PBench evaluation."""

from pbench.eval.metrics.effort import compute_effort_metrics
from pbench.eval.metrics.information import compute_information_metrics
from pbench.eval.metrics.penalty import compute_penalty_metrics
from pbench.eval.metrics.progress import compute_progress_metrics
from pbench.eval.metrics.task import compute_task_metrics


def default_metric_fns():
    """Return the default ordered metric-family registry.

    Values are callables that accept ``EvalContext`` and return ``MetricResult``.
    Keeping this as a function avoids import-time mutation and makes tests easy
    to isolate later.
    """

    return {
        "task": compute_task_metrics,
        "progress": compute_progress_metrics,
        "information": compute_information_metrics,
        "effort": compute_effort_metrics,
        "penalty": compute_penalty_metrics,
    }


__all__ = [
    "compute_effort_metrics",
    "compute_information_metrics",
    "compute_penalty_metrics",
    "compute_progress_metrics",
    "compute_task_metrics",
    "default_metric_fns",
]
