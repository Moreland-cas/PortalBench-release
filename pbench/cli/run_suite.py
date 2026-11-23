"""Create or resume a frozen track/harness/model batch."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pbench.experiments.batch_config import DEFAULT_PER_RUN_TIMEOUT_S


def parse_args(argv: list[str] | None = None, *, resume: bool = False) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog="Create: --track main --harness pbench_baseline_harness --model MODEL --appoint-map-number 32 --seed 42. "
               "Resume: python -m pbench.cli.run_suite resume BATCH_ID --gpus 0,2 --instances-per-gpu 10.",
    )
    parser.set_defaults(suite=None, name=None)
    if resume:
        parser.add_argument("suite", help="Existing batch id, including historical named ids.")
        parser.add_argument("--retry-provider-refusals", action="store_true",
                            help="Explicitly restart maps whose in-run refusal retries were exhausted; recorded in the invocation.")
    else:
        parser.add_argument("--name", help="Human-readable experiment name; need not be unique.")
    parser.set_defaults(track=None, harness=None, model=None, purpose=None)
    if not resume:
        parser.add_argument("--purpose", help="One-line batch purpose.")
        for component in ("track", "harness", "model"):
            parser.add_argument(f"--{component}", required=True, help=f"{component.title()} preset name or YAML path.")
    parser.add_argument("--seed", type=int, help="Seed for sampling unfinished maps in this invocation; generated and recorded when omitted.")
    maps = parser.add_mutually_exclusive_group()
    maps.add_argument("--appoint-map-list", type=Path, help="YAML map list: freeze this scope on creation, or select unfinished maps within an existing batch on resume.")
    maps.add_argument("--appoint-map-number", type=int, help="Sample up to N unfinished maps for this invocation; omitted means all remaining maps.")
    maps.add_argument("--difficulty", "--难度", choices=("easy", "medium", "hard"),
                      help="Use the current frozen difficulty map list from configs/map_sets/difficulties.yaml.")
    parser.add_argument("--results-root", type=Path, help="Records root; batches live in <root>/<batch-id> (default: ./results).")
    parser.add_argument("--runtime-config", type=Path, help="Machine runtime YAML for this invocation.")
    parser.add_argument("--gpus", help="GPU indices/ranges, e.g. 0,2 or 4-7.")
    parser.add_argument("--instances-per-gpu", "--instances_per_gpu", type=int, help="Concurrent instances per selected GPU.")
    parser.add_argument("--n-parallel", "--workers", dest="n_parallel", type=int, default=5, help="Total concurrent instances.")
    parser.add_argument("--job-timeout", type=float, default=DEFAULT_PER_RUN_TIMEOUT_S, help="Per-job wall timeout in seconds.")
    parser.add_argument("--display-base", type=int, default=100)
    parser.add_argument("--console-port-base", type=int, default=12000)
    parser.add_argument("--vnc-port-base", type=int, default=13000)
    parser.add_argument("--api-key", help="Model API key; otherwise OPENAI_API_KEY. Never persisted.")
    parser.add_argument("--dry-run", action="store_true", help="Validate and inspect the frozen batch without games or API calls.")
    parser.add_argument("--confirm-stopped", action="store_true", help="Confirm a previous remote batch owner has stopped.")
    args = parser.parse_args(argv)
    if args.difficulty:
        from pbench.experiments.composition import resolve_difficulty_map_list

        try:
            args.appoint_map_list = resolve_difficulty_map_list(args.difficulty)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    return args


def main(argv: list[str] | None = None) -> None:
    raw = list(sys.argv[1:] if argv is None else argv)
    resume = bool(raw and raw[0] == "resume")
    args = parse_args(raw[1:] if resume else raw, resume=resume)
    from pbench.experiments.batch import run_batch

    try:
        code = run_batch(args, resume=resume, supplied=raw)
    except (ValueError, OSError) as exc:
        raise SystemExit(f"batch rejected: {exc}") from exc
    raise SystemExit(code)


if __name__ == "__main__":
    main()
