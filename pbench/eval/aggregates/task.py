from __future__ import annotations

"""Cross-run aggregation for task metrics."""

from collections.abc import Sequence
from typing import Any

from pbench.eval.types import RunEvaluation


def summarize_task(runs: Sequence[RunEvaluation]) -> dict[str, Any]:
    successes = [
        bool(value)
        for run in runs
        if (value := _task_metric(run, "success")) is not None
    ]
    tts_success = [
        float(value)
        for run in runs
        if (value := _task_metric(run, "tts_success_only")) is not None
    ]
    tts_capped = [
        float(value)
        for run in runs
        if (value := _task_metric(run, "tts_capped")) is not None
    ]
    return {
        "success_rate": None if not successes else sum(successes) / len(successes),
        "success_count": sum(successes),
        "n": len(successes),
        "tts_success_only": None if not tts_success else sum(tts_success) / len(tts_success),
        "tts_success_only_n": len(tts_success),
        "tts_capped": None if not tts_capped else sum(tts_capped) / len(tts_capped),
        "tts_capped_n": len(tts_capped),
    }


def _task_metric(run: RunEvaluation, key: str) -> Any:
    return run.records.get("task", {}).get("metrics", {}).get(key)
