"""Automatically run a configured PortalBench baseline experiment."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from pbench.experiments.run_config import ExperimentConfig, load_experiment_config
from pbench.experiments.runner import run_experiment
from pbench.experiments.runtime_factory import create_runtime


# Normal benchmark outcomes exit 0; failures get distinct codes so batch
# drivers can choose between "abort the batch", "skip the map", and "fix the
# setup" without parsing run directories. The decisions.jsonl ``run_end`` record
# stays authoritative; exit codes are a convenience for shell-level logic.
from pbench.experiments.status import (
    EXIT_OK, EXIT_AGENT_ERROR, EXIT_ENVIRONMENT_ERROR, EXIT_INTERNAL_ERROR,
    EXIT_SETUP_ERROR, EXIT_INTERRUPTED, _exit_code,
)


def run(
    config: ExperimentConfig,
) -> tuple[dict[str, Any] | None, BaseException | None]:
    """Run one experiment and always return its terminal state.

    Returns ``(summary, exception)`` so ``main()`` can report and map exit
    codes for every outcome, including interrupts, instead of surfacing a
    bare traceback. ``run_experiment`` attaches the persisted ``run_end``
    summary to re-raised exceptions as ``pbench_run_summary``.
    """
    try:
        runtime = create_runtime(config, dynamic_resources=True)
    except BaseException as exc:
        return None, exc
    try:
        return run_experiment(runtime, config), None
    except BaseException as exc:
        return getattr(exc, "pbench_run_summary", None), exc
    finally:
        try:
            runtime.close()
        except Exception as close_exc:
            # A failing teardown must not replace the experiment's own result.
            print(f"Warning: runtime.close() failed: {close_exc}")


def _print_result_line(payload: dict[str, Any]) -> None:
    print("RUN_BASELINE_RESULT " + json.dumps(payload, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a configured PortalBench baseline experiment."
    )
    parser.add_argument(
        "config",
        help="Experiment YAML containing environment, agent, and run sections.",
    )
    args = parser.parse_args()
    try:
        config = load_experiment_config(args.config)
    except KeyboardInterrupt as exc:
        _print_result_line(
            {"status": "interrupted", "error_type": type(exc).__name__}
        )
        sys.exit(EXIT_INTERRUPTED)
    except Exception as exc:
        _print_result_line(
            {
                "status": "config_error",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        )
        sys.exit(EXIT_SETUP_ERROR)

    summary, exc = run(config)
    if exc is None:
        status = str(summary.get("status") or "stopped")
        _print_result_line(
            {
                "status": status,
                "completed": summary.get("completed"),
                "log_path": summary.get("log_path"),
            }
        )
        sys.exit(_exit_code(status))

    status = (summary or {}).get("status")
    if status is None:
        status = (
            "interrupted" if isinstance(exc, KeyboardInterrupt) else "setup_error"
        )
    _print_result_line(
        {
            "status": status,
            "completed": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "log_path": (summary or {}).get("log_path"),
        }
    )
    sys.exit(_exit_code(status))


if __name__ == "__main__":
    main()
