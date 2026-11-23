from __future__ import annotations

"""Milestone-weighted progress: sum of best prefixes / sum of map totals.

Each independent map-run contributes its own denominator. Deaths within a run
are already reduced to best-so-far prefixes by the per-run metric.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any
import math

from pbench.eval.types import RunEvaluation

TimeSeries = Sequence[dict[str, Any]]


def current_progress_at(series: TimeSeries, t: float, key: str = "normalized") -> float:
    """Return the step-function progress value at time ``t``."""

    value = 0.0
    for point in sorted(series, key=lambda item: float(item["t"])):
        if float(point["t"]) > t:
            break
        value = float(point.get(key, 0.0))
    return value


def progress_at_budgets(
    runs: Sequence[RunEvaluation],
    budgets: Sequence[float] = (60.0, 300.0),
) -> dict[str, Any]:
    valid = valid_progress_runs(runs)
    total = sum(total for _, total in valid)
    result = {"n": len(valid), "total_milestones": total,
              "excluded_runs": len(runs) - len(valid),
              "aggregation": "milestone_weighted_v1"}
    for budget in budgets:
        prefixes = [current_progress_at(_points(run), budget, "prefix")
                    for run, _ in valid]
        result[f"progress@{float(budget):g}s"] = (
            None if not total else sum(prefixes) / total
        )
    return result


def progress_curve(
    runs: Sequence[RunEvaluation],
    *,
    budget: float,
    step_seconds: float = 10.0,
) -> dict[str, Any]:
    valid = valid_progress_runs(runs)
    total = sum(total for _, total in valid)
    times = _time_grid(budget, step_seconds)
    means = []
    for t in times:
        prefixes = [current_progress_at(_points(run), t, "prefix")
                    for run, _ in valid]
        means.append(None if not total else sum(prefixes) / total)
    return {
        "times": times,
        "mean": means,
        "n": len(valid),
        "total_milestones": total,
        "aggregation": "milestone_weighted_v1",
    }


def summarize_progress(
    runs: Sequence[RunEvaluation],
    *,
    budgets: Sequence[float] | None = None,
    curve_step_seconds: float = 10.0,
    plot: bool = False,
    plot_path: str | Path | None = None,
) -> dict[str, Any]:
    budgets = progress_budgets_for(runs, budgets)
    max_budget = max(float(budget) for budget in budgets)
    valid = valid_progress_runs(runs)
    completed = sum(_prefix(run) for run, _ in valid)
    total = sum(total for _, total in valid)
    summary = {
        **progress_at_budgets(runs, budgets),
        "completed_milestones": completed,
        "final_progress": None if not total else completed / total,
        "curve": progress_curve(
            runs,
            budget=max_budget,
            step_seconds=curve_step_seconds,
        ),
    }
    if plot:
        summary["curve_plot"] = plot_progress_curve(
            summary["curve"],
            output_path=plot_path,
        )
    return summary


def progress_budgets_for(
    runs: Sequence[RunEvaluation], budgets: Sequence[float] | None = None,
) -> tuple[float, ...]:
    """Clip checkpoints to the common configured horizon, including its endpoint.

    Early success/call exhaustion keeps its terminal value to this horizon.
    Mixed-budget cohorts use their common range, never extrapolate shorter runs.
    """
    if budgets is not None and not budgets:
        raise ValueError("at least one progress budget is required")
    requested = tuple(float(t) for t in (budgets if budgets is not None else (60, 300, 600, 1200, 1800)))
    if any(not math.isfinite(t) or t <= 0 for t in requested):
        raise ValueError("progress budgets must be finite and positive")
    limits = [run.records.get("run", {}).get("metadata", {}).get("time_limit_seconds")
              for run in runs]
    known = [float(t) for t in limits
             if type(t) in (int, float) and math.isfinite(t) and t > 0]
    horizon = min(known) if known else (max(requested) if budgets is not None else 300.0)
    return tuple(sorted({*(t for t in requested if t <= horizon), horizon}))


def plot_progress_curve(
    curve: dict[str, Any],
    *,
    output_path: str | Path | None = None,
    title: str = "Milestone-weighted best-so-far progress",
):
    """Plot a summarized progress curve.

    Returns the saved path when ``output_path`` is provided; otherwise returns
    the matplotlib figure object for notebook-style use.
    """

    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError("plot_progress_curve requires matplotlib") from exc

    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(curve["times"], curve["mean"], marker="o", linewidth=1.8)
    ax.set_title(title)
    ax.set_xlabel("Cumulative game time (s)")
    ax.set_ylabel("Milestone-weighted progress")
    ax.set_ylim(0.0, 1.0)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()

    if output_path is None:
        return fig
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160)
    plt.close(fig)
    return str(output_path)


def valid_progress_runs(
    runs: Sequence[RunEvaluation],
) -> list[tuple[RunEvaluation, float]]:
    """The scored cohort shared by progress and its accompanying token timeline."""
    valid = []
    for run in runs:
        progress = run.records.get("progress", {})
        progress_total = progress.get("metadata", {}).get("total", 0.0)
        prefix = progress.get("metrics", {}).get("max_prefix")
        if (type(prefix) in (int, float) and type(progress_total) in (int, float)
                and math.isfinite(prefix) and math.isfinite(progress_total)
                and 0 <= prefix <= progress_total and progress_total > 0):
            valid.append((run, float(progress_total)))
    return valid


def _prefix(run: RunEvaluation) -> float:
    return float(run.records["progress"]["metrics"]["max_prefix"])


def _points(run: RunEvaluation) -> TimeSeries:
    return run.records["progress"].get("series", {}).get("time_curve", [])


def _time_grid(budget: float, step_seconds: float) -> list[float]:
    if budget < 0:
        raise ValueError(f"budget must be non-negative, got {budget!r}")
    if step_seconds <= 0:
        raise ValueError(f"step_seconds must be positive, got {step_seconds!r}")

    times = []
    t = 0.0
    while t < budget:
        times.append(t)
        t += step_seconds
    if not times or times[-1] != budget:
        times.append(float(budget))
    return times
