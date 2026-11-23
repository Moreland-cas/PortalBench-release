from __future__ import annotations

"""Single-run evaluation entrypoints."""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence

from pbench.eval.metrics import default_metric_fns
from pbench.eval.completion import validate_completion_consistency
from pbench.eval.types import EvalContext, MetricResult, RunEvaluation
from pbench.eval.session_loader import build_eval_context, build_eval_context_from_memory


def evaluate_run(
    session_path: str | Path,
    *,
    metrics: Sequence[str] | None = None,
) -> RunEvaluation:
    """Evaluate one run from ``events.json``."""

    ctx = build_eval_context(session_path=session_path)
    return evaluate_context(
        ctx,
        session_path=Path(session_path),
        metrics=metrics,
    )


def evaluate_memory_run(
    *,
    session_payload: dict[str, Any],
    map_spec: dict[str, Any] | None = None,
    session_path: str | Path = "<memory>",
    metrics: Sequence[str] | None = None,
) -> RunEvaluation:
    """Evaluate one run from an in-memory session payload."""

    ctx = build_eval_context_from_memory(
        session_payload=session_payload,
        map_spec=map_spec,
        session_path=session_path,
    )
    return evaluate_context(
        ctx,
        session_path=Path(session_path),
        metrics=metrics,
    )


def evaluate_context(
    ctx: EvalContext,
    *,
    session_path: Path,
    metrics: Sequence[str] | None = None,
) -> RunEvaluation:
    """Evaluate one already-built evaluation context."""

    completion_warnings = validate_completion_consistency(ctx)
    results = [metric_fn(ctx) for metric_fn in select_metric_fns(metrics)]
    records = build_run_records(
        results,
        run_metadata={
            "time_limit_seconds": ctx.session.time_limit_seconds,
            "created_time": ctx.session.created_time,
            "map_spec_source": ctx.map_spec_source,
        },
    )
    if completion_warnings:
        records["run"]["diagnostics"] = {"completion_warnings": completion_warnings}
    return RunEvaluation(
        run_id=ctx.session.run_id,
        map_id=ctx.session.map_id,
        session_path=session_path,
        records=records,
    )


def build_run_records(
    results: Sequence[MetricResult],
    *,
    run_metadata: dict[str, Any],
) -> dict[str, Any]:
    """Build the public per-run record grouped by metric family."""

    records: dict[str, Any] = {
        "run": {
            "metadata": run_metadata,
        },
    }
    for result in results:
        if result.name in records:
            raise ValueError(f"duplicate metric family: {result.name}")

        record: dict[str, Any] = {
            "metrics": group_family_keys(result.values, result.name),
        }
        if result.metadata:
            record["metadata"] = group_family_keys(result.metadata, result.name)
        if result.series:
            record["series"] = group_family_keys(result.series, result.name)
        if result.diagnostics:
            record["diagnostics"] = result.diagnostics
        records[result.name] = record
    return records


def group_family_keys(flat: dict[str, Any], family: str) -> dict[str, Any]:
    """Convert ``family/name`` keys into a nested family-local dictionary."""

    prefix = f"{family}/"
    local: dict[str, Any] = {}
    for key, value in flat.items():
        if not key.startswith(prefix):
            raise ValueError(f"key {key!r} does not belong to family {family!r}")
        local[key.removeprefix(prefix)] = value
    return group_slash_keys(local)


def group_slash_keys(flat: dict[str, Any]) -> dict[str, Any]:
    """Convert ``family/name`` keys into nested dictionaries."""

    grouped: dict[str, Any] = {}
    for key, value in flat.items():
        parts = key.split("/")
        cursor = grouped
        for part in parts[:-1]:
            existing = cursor.setdefault(part, {})
            if not isinstance(existing, dict):
                raise ValueError(f"metric key conflicts with nested key: {key}")
            cursor = existing
        leaf = parts[-1]
        if leaf in cursor:
            raise ValueError(f"duplicate nested key: {key}")
        cursor[leaf] = value
    return grouped


def select_metric_fns(metrics: Sequence[str] | None = None):
    """Return metric functions selected from the default registry."""

    registry = default_metric_fns()
    names = tuple(registry.keys()) if metrics is None else tuple(metrics)
    unknown = [name for name in names if name not in registry]
    if unknown:
        available = ", ".join(registry.keys())
        raise ValueError(
            f"unknown metric family {unknown}; available metric families: {available}"
        )
    return [registry[name] for name in names]


def evaluation_payload(result: RunEvaluation) -> dict[str, Any]:
    """Return the public JSON payload for one evaluated run."""

    return {
        "run_id": result.run_id,
        "map_id": result.map_id,
        "session_path": result.session_path.name,
    } | result.records


def serve_evaluation_payload(
    payload: dict[str, Any],
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    open_browser: bool = False,
) -> None:
    """Serve an already-built evaluation payload as the local web UI."""

    from pbench.eval.html_report import build_eval_html, serve_html

    serve_html(
        build_eval_html(payload),
        host=host,
        port=port,
        open_browser=open_browser,
    )


def serve_memory_run(
    *,
    session_payload: dict[str, Any],
    map_spec: dict[str, Any] | None = None,
    session_path: str | Path = "<memory>",
    metrics: Sequence[str] | None = None,
    host: str = "127.0.0.1",
    port: int = 8766,
    open_browser: bool = False,
) -> None:
    """Evaluate in-memory data and serve the local web UI."""

    result = evaluate_memory_run(
        session_payload=session_payload,
        map_spec=map_spec,
        session_path=session_path,
        metrics=metrics,
    )
    serve_evaluation_payload(
        evaluation_payload(result),
        host=host,
        port=port,
        open_browser=open_browser,
    )


def resolve_session_path(run_dir: str | Path) -> Path:
    """Resolve ``events.json`` from a run directory."""

    run_dir = Path(run_dir).expanduser().resolve()
    if not run_dir.is_dir():
        raise NotADirectoryError(f"run directory not found: {run_dir}")

    session_path = run_dir / "events.json"
    if not session_path.exists():
        candidates = sorted(run_dir.glob("*_events.json"))
        if not candidates:
            raise FileNotFoundError(f"{run_dir}: expected events.json")
        session_path = candidates[0]

    return session_path


def test_evaluate_run(
    run_dir: str | Path,
) -> RunEvaluation:
    """Run the evaluator on a local debug session and print the result."""

    run_dir = Path(run_dir)
    result = evaluate_run(session_path=run_dir / "events.json")
    payload = evaluation_payload(result)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return result


def main(argv: Sequence[str] | None = None) -> None:
    """Evaluate one run from the command line."""

    parser = argparse.ArgumentParser(description="Evaluate one PBench session run.")
    parser.add_argument(
        "run_dir",
        type=Path,
        help="Run directory containing events.json.",
    )
    parser.add_argument(
        "--metrics",
        nargs="+",
        default=None,
        help="Metric families to compute. Defaults to all registered families.",
    )
    parser.add_argument(
        "--html",
        nargs="?",
        const="",
        metavar="PATH",
        help="Save a standalone HTML report (default: <run_dir>/evaluation.html).",
    )
    parser.add_argument(
        "--webvis",
        action="store_true",
        help="Serve a local web visualization of the evaluation result.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Web visualization bind host.")
    parser.add_argument("--port", type=int, default=8766, help="Preferred web port.")
    args = parser.parse_args(argv)

    session_path = resolve_session_path(args.run_dir)
    result = evaluate_run(
        session_path=session_path,
        metrics=args.metrics,
    )
    payload = evaluation_payload(result)

    if args.html is not None:
        from pbench.eval.report import write_run_report

        report_path = write_run_report(result, Path(args.html) if args.html else None)
        print(f"HTML report: {report_path}", file=sys.stderr)

    if args.webvis:
        serve_evaluation_payload(
            payload,
            host=str(args.host),
            port=int(args.port),
            open_browser=True,
        )
        return

    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
