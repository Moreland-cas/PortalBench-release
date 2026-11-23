from __future__ import annotations

"""Task completion metrics.

Planned metrics:
- ``task/success``: whether final progress or an exit-door pass occurred within budget.
- ``task/tts_success_only``: success time for successful runs; aggregation
  should average this only over successful runs.
- ``task/tts_capped``: success time if successful, otherwise the configured
  time cap.
"""

from pbench.eval.types import EvalContext, MetricResult
from pbench.eval.events import session_success, success_time


def compute_task_metrics(ctx: EvalContext) -> MetricResult:
    """Compute task completion metrics for one run."""

    success = session_success(ctx.session, ctx.map_spec)
    t_success = success_time(ctx.session, ctx.map_spec)
    tts_success_only = t_success if success else None
    tts_capped = t_success if success and t_success is not None else ctx.time_limit_seconds

    return MetricResult(
        name="task",
        values={
            "task/success": success,
            "task/tts_success_only": tts_success_only,
            "task/tts_capped": tts_capped,
        },
    )
