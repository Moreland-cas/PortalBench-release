"""Manage experiment records and evaluate stored suites."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pbench.experiments.registry import (
    RESULTS_NAME, _read_json, _dir_size_human, default_results_root, list_batches,
    read_meta, row_for, set_purpose, prune_data, update_meta,
)
from pbench.io import atomic_write_json
from pbench.experiments.results import evaluate_batch

def print_results_table(rows: list[dict[str, Any]]) -> None:
    headers = ("map", "status", "done", "prog", "prog_raw", "dec", "calls", "wall_s")
    keys = (
        "map",
        "status",
        "completed",
        "progress_max",
        "progress_raw",
        "decisions",
        "model_calls",
        "wall_s",
    )

    def fmt(value: Any) -> str:
        if value is None:
            return "-"
        if isinstance(value, bool):
            return "Y" if value else "N"
        if isinstance(value, float):
            return f"{value:.3g}"
        return str(value)

    lines = [[fmt(row.get(key)) for key in keys] for row in rows]
    if lines:
        widths = [
            max(len(header), *(len(cell) for cell in column))
            for header, column in zip(headers, zip(*lines))
        ]
    else:
        widths = [len(header) for header in headers]

    def fmt_row(items: list[str]) -> str:
        return "  ".join(item.ljust(width) for item, width in zip(items, widths))

    print(fmt_row(list(headers)))
    for line in lines:
        print(fmt_row(line))


def print_table(rows: list[dict[str, Any]]) -> None:
    headers = ("created_at", "id", "name", "host", "purpose")

    def cells(row: dict[str, Any]) -> list[str]:
        purpose = row.get("purpose") or "-"
        if len(purpose) > 60:
            purpose = purpose[:57] + "..."
        return [(row.get("created_at") or "")[:19], str(row.get("id")), row.get("name") or "-", row.get("host") or "-", purpose]

    lines = [cells(row) for row in rows]
    if lines:
        widths = [
            max(len(header), *(len(cell) for cell in column))
            for header, column in zip(headers, zip(*lines))
        ]
    else:
        widths = [len(header) for header in headers]

    def fmt_row(items: list[str]) -> str:
        return "  ".join(item.ljust(width) for item, width in zip(items, widths))

    print(fmt_row(list(headers)))
    for line in lines:
        print(fmt_row(line))


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)

    list_parser = commands.add_parser("list", help="print the experiment table")
    list_parser.add_argument("--id", help="filter by exact experiment id")
    list_parser.add_argument("--json", action="store_true", help="print rows as JSON")

    list_parser.add_argument("--name", help="filter by exact experiment name (may return several batches)")

    show_parser = commands.add_parser("show", help="print one experiment's full record")
    show_parser.add_argument("id")

    status_parser = commands.add_parser("status", help="show composed batch progress; omit id for all batches")
    status_parser.add_argument("id", nargs="?")
    status_parser.add_argument("--json", action="store_true")
    status_parser.add_argument("--live", action="store_true",
                               help="Read worker snapshots only, without scanning decision logs or evaluating results.")

    compare_parser = commands.add_parser("compare", help="compare complete batches on matching maps")
    compare_parser.add_argument("left")
    compare_parser.add_argument("right")
    compare_parser.add_argument("--common-maps", action="store_true", help="explicitly compare only the intersection")
    compare_parser.add_argument("--output", type=Path)

    note_parser = commands.add_parser("note", help="set or replace an experiment's purpose text")
    note_parser.add_argument("id")
    note_parser.add_argument("text", nargs="+", help="purpose text (joined with spaces)")

    rename_parser = commands.add_parser("rename", help="change the display name without moving batch data")
    rename_parser.add_argument("id")
    rename_parser.add_argument("name")

    results_parser = commands.add_parser("results", help="print an experiment's per-run table")
    results_parser.add_argument("id")

    evaluate_parser = commands.add_parser(
        "evaluate", help="write results.json and standalone HTML reports for experiments"
    )
    evaluate_parser.add_argument(
        "suite_dirs", nargs="+", metavar="ID_OR_DIR",
        help="experiment ids under --results-root, or existing experiment directories",
    )
    evaluate_parser.add_argument('--allow-partial', action='store_true',
                                 help='Write partial-results.json and partial-report.html; keep complete results untouched.')
    report_parser = commands.add_parser("report", help="overlay multiple saved batch results in one offline HTML report")
    report_parser.add_argument("ids", nargs="+", metavar="ID_OR_SNAPSHOT", help="Two or more batch IDs, directories or saved result JSON files")
    report_parser.add_argument("--allow-partial", action="store_true", help="Explicitly allow audited partial snapshots")
    report_parser.add_argument("--output", type=Path, help="Output HTML; defaults to results/comparison-report.html")
    stop_parser = commands.add_parser('stop', help='Request cleanup, wait for exit, then write a result snapshot')
    stop_parser.add_argument('id')
    stop_parser.add_argument('--wait', type=float, default=60, dest='wait_seconds')
    stop_parser.add_argument('--after-current', action='store_true',
                             help='Stop dispatching new maps; let active maps finish and return immediately')
    stop_parser.add_argument('--reason', help='Record the operational reason for stopping')
    extend_parser = commands.add_parser('extend', help='Extend current invocation job wall deadlines from each job start')
    extend_parser.add_argument('id')
    extend_parser.add_argument('--job-timeout', required=True, type=float)

    limit_parser = commands.add_parser('set-output-limit',
        help='Add max_tokens to an inactive batch; preserve historical raw artifacts')
    limit_parser.add_argument('id')
    limit_parser.add_argument('--max-tokens', required=True, type=int)
    limit_parser.add_argument('--dry-run', action='store_true')

    prune_parser = commands.add_parser(
        "prune-data",
        help="delete map attempts for explicitly named inactive batches; keep records",
    )
    prune_parser.add_argument("ids", nargs="+", metavar="BATCH_ID", help="Batch ids whose raw attempts will be removed.")

    parser.add_argument("--results-root", dest="runs_root", type=Path, default=None, help="Experiment records directory; defaults to ./results.")
    for command_parser in commands.choices.values():
        command_parser.add_argument(
            "--results-root", dest="runs_root", type=Path, default=argparse.SUPPRESS,
            help="Experiment records directory; defaults to ./results.",
        )
    args = parser.parse_args(argv)
    runs_root = args.runs_root or default_results_root()

    if args.command == 'set-output-limit':
        from pbench.experiments.output_limit import set_output_limit
        if Path(args.id).name != args.id or args.id in {'.', '..'}:
            parser.error('batch id must be a single directory name')
        print(json.dumps(set_output_limit(runs_root / args.id, args.max_tokens,
                                         dry_run=args.dry_run), indent=2))
        return

    if args.command == "status":
        from pbench.experiments.batch import scan_batch
        paths = [runs_root / args.id] if args.id else sorted(runs_root.glob("*/experiment.json"))
        output = []
        for path in paths:
            directory = path.parent if path.name == "experiment.json" else path
            meta = read_meta(directory)
            if not meta or meta.get("batch_version") != 1:
                if args.id:
                    parser.error(f"not a composed batch: {args.id}")
                continue
            if args.live:
                from pbench.live_status import live_batch
                state = live_batch(directory, meta)
            else:
                state = scan_batch(directory, meta)
            state["components"] = meta["components"]
            output.append(state)
        if args.json:
            print(json.dumps(output, ensure_ascii=False, indent=2))
        elif args.live:
            print("id | map | phase | game_s | interactions | responses | snapshot_age_s | alive")
            for state in output:
                for row in state['maps']:
                    live = row['live'] or {}
                    phase = live.get('phase', 'unavailable')
                    if live.get('snapshot_state') not in (None, 'live'):
                        phase = f"{live['snapshot_state']} (last: {phase})"
                    print(f"{state['id']} | {row['map']} | {phase} | "
                          f"{live.get('game_time_seconds')} | {live.get('interaction_count')} | "
                          f"{live.get('completed_model_calls')} | {live.get('snapshot_age_seconds')} | {live.get('alive')}")
        else:
            print("id | track | harness | model | valid/expected | pending running interrupted error")
            for state in output:
                components = state["components"]
                c = state["counts"]
                print(f"{state['id']} | {components['track']['name']} | {components['harness']['name']} | "
                      f"{components['model']['name']} | {c['valid']}/{state['expected']} | "
                      f"{c['pending']} {c['running']} {c['interrupted']} {c['error']}")
    elif args.command == 'extend':
        from pbench.experiments.runtime_control import request_control
        request_control(runs_root / args.id, timeout=args.job_timeout)
        print(f'{args.id}: job wall timeout extended to {args.job_timeout:g}s from each job start')
    elif args.command == 'stop':
        from pbench.experiments.runtime_control import request_control, stop_batch
        directory = runs_root / args.id
        if args.after_current:
            request_control(directory, drain=True, reason=args.reason)
            print(f'{args.id}: drain requested; active maps may finish, no new maps will be dispatched')
            return
        state = stop_batch(directory, wait_seconds=args.wait_seconds, reason=args.reason)
        print(f'{args.id}: owner and workers exited; counts={state["counts"]}')
        try:
            evaluate_batch(directory, allow_partial=not state['complete'])
        except Exception as exc:
            print(f'Batch stopped; report generation failed: {type(exc).__name__}: {exc}')
    elif args.command == "compare":
        from pbench.experiments.comparison import compare_batches
        try:
            report = compare_batches(runs_root / args.left, runs_root / args.right, common_maps=args.common_maps)
        except ValueError as exc:
            parser.error(str(exc))
        if args.output:
            atomic_write_json(args.output, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "report":
        from pbench.eval.compare_report import write_comparison_report
        report = write_comparison_report(args.ids, results_root=runs_root,
                                         output=args.output or runs_root / "comparison-report.html",
                                         allow_partial=args.allow_partial)
        print(f"Comparison report: {report}")
    elif args.command == "list":
        rows = list_batches(runs_root)
        if args.id:
            rows = [row for row in rows if row.get("id") == args.id]
        if args.name:
            rows = [row for row in rows if row.get("name") == args.name]
        if args.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
        elif not rows:
            print("no batch records found")
        else:
            print_table(rows)
    elif args.command == "show":
        meta = read_meta(runs_root / args.id)
        if meta is None:
            raise SystemExit(f"no experiment record for {args.id}")
        print(json.dumps(meta, indent=1, ensure_ascii=False))
    elif args.command == "note":
        suite_dir = runs_root / args.id
        if row_for(suite_dir) is None:
            raise SystemExit(f"no experiment record for {args.id}")
        set_purpose(suite_dir, " ".join(args.text))
        print(f"{args.id}: purpose set")
    elif args.command == "rename":
        suite_dir = runs_root / args.id
        if row_for(suite_dir) is None:
            raise SystemExit(f"no experiment record for {args.id}")
        update_meta(suite_dir, name=args.name)
        print(f"{args.id}: name set")
    elif args.command == "results":
        payload = _read_json(runs_root / args.id / RESULTS_NAME)
        if payload is None:
            raise SystemExit(
                f"no results.json for {args.id} "
                f"(run: python -m pbench.cli.experiments evaluate {args.id} "
                f'--results-root "{runs_root}")'
            )
        meta = read_meta(runs_root / args.id)
        if meta is None or not payload.get("complete"):
            raise ValueError(f"no complete batch result for {args.id}; evaluate the batch first")
        print_results_table(payload.get("runs", []))
    elif args.command == "evaluate":
        suite_dirs = []
        for name in args.suite_dirs:
            suite_dir = Path(name)
            if not suite_dir.is_dir():
                suite_dir = runs_root / suite_dir
            if not suite_dir.is_dir():
                parser.error(f"experiment directory not found: {suite_dir}")
            suite_dirs.append(suite_dir)
        for suite_dir in suite_dirs:
            evaluate_batch(suite_dir, **({'allow_partial': True} if args.allow_partial else {}))
    elif args.command == "prune-data":
        stats = prune_data(args.ids, runs_root=runs_root)
        print(
            f"pruned {stats['pruned']} experiments, "
            f"freed {_dir_size_human(stats['freed_bytes'])}; records kept"
        )
def main(argv: list[str] | None = None) -> None:
    try:
        _main(argv)
    except (ValueError, OSError) as exc:
        raise SystemExit(f"batch management rejected: {exc}") from exc


if __name__ == "__main__":
    main()
