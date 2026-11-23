"""Frozen composed batches with append-only attempts and explicit resume."""
from __future__ import annotations
from pbench.experiments.batch_config import budget_kwargs

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
import random
import secrets
from pathlib import Path
import socket
import uuid

import psutil
import yaml

from pbench.experiments.provenance import source_identity
from pbench.experiments.composition import compose, select_maps
from pbench.experiments.batch_config import (
    DEFAULT_RUNTIME_CONFIG, SPECS_DIR, dump_config, parse_gpu_spec,
    render_batch_config,
)
from pbench.experiments.registry import (
    _data_roots, data_dir_for, default_results_root, read_meta, write_meta,
)
from pbench.profile import profile_identity
from pbench.io import atomic_write_json
from pbench.io import load_json as read_json
from pbench.io.locking import file_lock
from pbench.experiments.inspection import AttemptInspection, inspect_attempt
from pbench.experiments.storage import batch_conditions, write_locator
from pbench.experiments.runtime_control import load_control, process_alive

def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def path_reference(path: Path, base: Path) -> str:
    from pbench.paths import relative_reference
    return relative_reference(path, base)


def _finish_attempt(attempt: Path, entry: dict, *, control=None) -> None:
    """Finalize driver metadata once; never manufacture worker trace events."""
    path = attempt / 'record.json'
    record = read_json(path)
    outcome = dict(entry)
    if outcome.get('run_dir'):
        outcome['run_dir'] = path_reference(Path(outcome['run_dir']), attempt)
    if record.get('state') == 'finished' and 'outcome' in record:
        if record['outcome'] != outcome:
            raise ValueError(f'cannot change finalized attempt outcome: {attempt}')
        return
    if outcome.get('status') == 'interrupted' and control is not None:
        from pbench.live_status import read_live
        live = read_live(attempt) or {}
        try:
            request = load_control(control.path)
        except (OSError, ValueError):
            request = {}
        record['termination'] = {
            'reason': request.get('stop_reason') or 'user_requested',
            'requested_at': request.get('stop_requested_at'),
            'last_observed_phase': live.get('phase'),
            'last_request_at': live.get('last_request_at'),
            'request_attempts': live.get('request_attempts'),
            'completed_model_calls': live.get('completed_model_calls'),
            'request_usage_unknown': live.get('request_in_flight',
                live.get('phase') == 'api_request' if live.get('phase') else None),
        }
    record.update(state='finished', finished_at=now(), outcome=outcome)
    atomic_write_json(path, record)


@contextmanager
def batch_lock(data_dir: Path, *, confirm_stopped: bool):
    """Single-machine batch ownership; no heartbeat and no automatic remote takeover."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(data_dir / "owner.lock") as acquired:
        if not acquired:
            raise ValueError("batch is already running on this host")
        with _batch_owner(data_dir, confirm_stopped=confirm_stopped) as owner:
            yield owner


@contextmanager
def _batch_owner(data_dir: Path, *, confirm_stopped: bool):
    """Ownership metadata, inspected and replaced only while owner.lock is held."""
    path = data_dir / "active.json"
    if path.exists():
        previous = read_json(path)
        if previous.get("host") == socket.gethostname():
            if process_alive(previous):
                raise ValueError("batch is already running on this host")
            for worker in previous.get("workers", []):
                if process_alive(worker):
                    raise ValueError("an old batch worker is still alive; stop it before resuming")
        elif not confirm_stopped:
            raise ValueError("batch has a remote owner; confirm it stopped with --confirm-stopped")
        # Preserve ownership evidence before replacing stale metadata.
        atomic_write_json(data_dir / f"stale-owner-{uuid.uuid4().hex}.json", previous)
    owner = {"host": socket.gethostname(), "pid": os.getpid(),
             "process_started": psutil.Process().create_time(), "started_at": now(), "workers": []}
    atomic_write_json(path, owner)
    try:
        yield owner
    finally:
        if not any(process_alive(worker) for worker in owner["workers"]):
            try:
                current = read_json(path)
            except (OSError, ValueError):
                current = {}
            keys = ("host", "pid", "process_started", "started_at")
            if all(current.get(key) == owner[key] for key in keys):
                path.unlink(missing_ok=True)


@dataclass
class BatchInspection:
    status: dict
    selected: dict[str, AttemptInspection]


def attempt_verdict(attempt: Path, meta: dict, map_item: dict) -> tuple[Path | None, str]:
    inspection = inspect_attempt(attempt, meta, map_item)
    return (inspection.path if inspection.valid else None), inspection.reason


def _saved_selection(suite_dir: Path) -> dict:
    """Keep previous valid references even if a later status scan loses the data."""
    saved = {}
    for name in ("status.json", "results.json"):
        if (suite_dir / name).is_file():
            saved.update(read_json(suite_dir / name).get("selection", {}))
    return saved


def _selection_available(name: str, selected: dict, roots: list[Path]) -> bool:
    return any((root / "maps" / Path(name).stem / selected["attempt"]).is_dir() for root in roots)


def scan_batch(suite_dir: Path, meta: dict | None = None, *, persist: bool = True) -> dict:
    """Public JSON status view; parsed inputs live only for this operation."""
    return inspect_batch(suite_dir, meta, persist=persist).status


def inspect_batch(suite_dir: Path, meta: dict | None = None, *, persist: bool = True) -> BatchInspection:
    meta = meta or read_meta(suite_dir)
    if not meta or meta.get("batch_version") != 1:
        raise ValueError("not a composed batch")
    roots = _data_roots(suite_dir)
    active = []
    for root in roots:
        try:
            active.append(read_json(root / "active.json"))
        except FileNotFoundError:
            pass  # The driver may remove active.json as a status scan begins.
    rows, selection, selected = [], {}, {}
    attempt_usage = {'selected': _empty_usage(), 'nonselected': _empty_usage()}
    cost_groups = {name: _empty_usage() for name in ('benchmark', 'retry_overhead', 'pending')}
    saved = _saved_selection(suite_dir)
    for item in meta["maps"]:
        attempts = sorted(set(path for root in roots for path in
                              (root / "maps" / Path(item["map"]).stem).glob("attempt-*")),
                          key=lambda p: (p.name, str(p)))
        chosen, histories = None, []
        previous = saved.get(item["map"])
        missing_selected = previous is not None and not _selection_available(item["map"], previous, roots)
        if missing_selected:
            selection[item["map"]] = previous
            # Missing selected raw data cannot prove zero benchmark spend.
            cost_groups['benchmark']['attempts'] += 1
            cost_groups['benchmark']['missing_logs'] += 1
        for attempt in attempts:
            inspection = inspect_attempt(attempt, meta, item, suite_dir=suite_dir)
            run = inspection.path if inspection.valid else None
            reason, record = inspection.reason, inspection.record
            state = "valid" if run else "error"
            if not run and reason in {"missing_run", "no_run_end", "human_stop", "stopped"}:
                state = "interrupted" if record.get("state") != "pending" else "pending"
                if record.get("state") == "running" and any(
                    worker.get("pid") == record.get("pid") and
                    worker.get("process_started") == record.get("process_started") and
                    (owner.get("host") != socket.gethostname() or process_alive(worker))
                    for owner in active for worker in owner.get("workers", [])
                ):
                    state = "running"
            histories.append({"attempt": attempt.name, "path": path_reference(attempt, suite_dir), "state": state,
                              "reason": reason, "run_dir": path_reference(run, suite_dir) if run else None,
                              "resume_blocked": bool(inspection.log and
                                  inspection.log.error_type == 'ProviderRefusalError'),
                              "model_errors": inspection.log.model_error_categories if inspection.log else {}})
            from pbench.live_status import read_live
            histories[-1]['live'] = read_live(attempt)
            if run and chosen is None and not missing_selected:
                chosen = run
                selected[item["map"]] = inspection
                selection[item["map"]] = {"attempt": attempt.name,
                    "run_id": record["run_id"],
                    "run_dir": path_reference(run, suite_dir)}
            _add_attempt_usage(attempt_usage['selected' if selected.get(item['map']) is inspection else 'nonselected'],
                               inspection)
            # A live/latest unfinished attempt may still become the scored one.
            # Older or terminal unselected attempts can no longer contribute.
            cost_group = ('benchmark' if selected.get(item['map']) is inspection else
                          'retry_overhead' if attempt != attempts[-1] or
                          record.get('state') == 'finished' or
                          (inspection.log and inspection.log.run_end_present) else 'pending')
            _add_attempt_usage(cost_groups[cost_group], inspection)
        rows.append({"map": item["map"], "state": "error" if missing_selected else "valid" if chosen else
                     (histories[-1]["state"] if histories else "pending"), "attempts": histories,
                     "live": histories[-1]['live'] if histories else None,
                     **({"reason": "selected_raw_data_missing"} if missing_selected else {})})
    counts = {state: sum(row["state"] == state for row in rows)
              for state in ("pending", "running", "valid", "interrupted", "error")}
    result = {"id": meta["id"], "observed_at": now(), "pruned": (suite_dir / "pruned.json").is_file(), "complete": bool(rows) and counts["valid"] == len(rows),
              "expected": len(rows), "counts": counts, "maps": rows, "selection": selection}
    processes = []
    for owner in active:
        remote = owner.get('host') != socket.gethostname()
        processes.append({'host': owner.get('host'), 'pid': owner.get('pid'),
                          'process_started': owner.get('process_started'),
                          'invocation_id': owner.get('invocation_id'),
                          'alive': None if remote else process_alive(owner),
                          'workers': [{**worker, 'alive': None if remote else process_alive(worker)}
                                      for worker in owner.get('workers', [])]})
    is_active = any(owner['alive'] is not False or any(w['alive'] is not False for w in owner['workers'])
                    for owner in processes)
    controls, control_warnings = [], []
    for path in (suite_dir / 'runtime-controls').glob('*.json'):
        try:
            controls.append(load_control(path))
        except (OSError, ValueError) as exc:
            control_warnings.append(f'{path.name}: {exc}')
    if is_active:
        # A stopped previous invocation cannot label a new owner "stopping",
        # including during preflight before the new control file is created.
        identities = ('host', 'pid', 'process_started', 'invocation_id')
        controls = [control for control in controls if any(
            all(control.get(key) == owner.get(key) for key in identities)
            for owner, process in zip(active, processes)
            if process['alive'] is not False or any(w['alive'] is not False for w in process['workers']))]
    latest = max(controls, key=lambda value: datetime.fromisoformat(value['started_at']), default={})
    result['lifecycle'] = ('stopping' if is_active and latest.get('stop_requested') else
                           'draining' if is_active and latest.get('drain_requested') else
                           'running' if is_active else 'complete' if result['complete'] else
                           'stopped' if latest.get('stop_requested') or latest.get('drain_requested') else 'incomplete')
    result['processes'] = processes
    result['active_owner_count'] = (None if any(p['alive'] is None for p in processes) else
                                    sum(p['alive'] for p in processes))
    worker_liveness = [w['alive'] for p in processes for w in p['workers']]
    result['live_worker_count'] = (None if None in worker_liveness else sum(worker_liveness))
    result['runtime_control'] = latest or None
    result['control_warnings'] = control_warnings
    for group in attempt_usage.values():
        unknown = any(group[key] for key in ('failed_attempts_with_unknown_usage', 'missing_cost_usage_calls',
                                            'incomplete_traces', 'missing_logs'))
        group['cost_usd_total'] = None if unknown else group['reported_cost_usd']
    result['attempt_usage'] = attempt_usage
    from pbench.experiments.costs import cost_breakdown
    result['cost_breakdown'] = cost_breakdown(cost_groups)
    if persist:
        atomic_write_json(suite_dir / "status.json", result)
    return BatchInspection(status=result, selected=selected)


def _empty_usage() -> dict:
    return dict(attempts=0, calls=0, reported_input_tokens=0, reported_output_tokens=0,
                reported_cost_usd=0, failed_attempts_with_unknown_usage=0,
                missing_input_usage_calls=0, missing_output_usage_calls=0,
                missing_cost_usage_calls=0, incomplete_traces=0, missing_logs=0, model_errors={})


def _add_attempt_usage(group: dict, attempt: AttemptInspection) -> None:
    """Accumulate once while inspecting; do not retain discarded attempt contexts."""
    group['attempts'] += 1
    if attempt.log is None:
        group['missing_logs'] += 1
        return
    usage = attempt.log.usage
    for category, count in attempt.log.model_error_categories.items():
        group['model_errors'][category] = group['model_errors'].get(category, 0) + count
    for key, value in {
        'calls': usage.calls, 'reported_input_tokens': usage.reported_prompt_tokens,
        'reported_output_tokens': usage.reported_completion_tokens,
        'reported_cost_usd': usage.reported_cost_usd,
        'failed_attempts_with_unknown_usage': usage.failed_attempts,
        'missing_input_usage_calls': usage.missing_prompt_usage_calls,
        'missing_output_usage_calls': usage.missing_completion_usage_calls,
        'missing_cost_usage_calls': usage.calls - usage.cost_reported_calls,
        'incomplete_traces': int(not usage.trace_complete or not attempt.log.run_end_present),
    }.items():
        group[key] += value


def verify_resume(suite_dir: Path, meta: dict, *,
                  runtime_config: Path = DEFAULT_RUNTIME_CONFIG) -> tuple[dict, list[Path]]:
    batch_conditions(meta)
    maps = []
    for item in meta["maps"]:
        # Historical batches may carry a map copy; otherwise use this checkout.
        path = suite_dir / item["map_path"]
        if not path.is_file():
            path = SPECS_DIR / item["map"]
        if not path.is_file():
            raise FileNotFoundError(path)
        maps.append(path)
    return meta["config"], maps


def _resolve_batch_settings(template: dict, budget: dict, runtime: Path, map_path: Path) -> dict:
    """Resolve all defaults once, before registering a new batch."""
    import tempfile
    from pbench.experiments.run_config import load_experiment_config
    from pbench.experiments.provenance import scientific_settings
    with tempfile.TemporaryDirectory(prefix="pbench-config-") as temp:
        config_path = Path(temp) / "experiment.yaml"
        config_path.write_text(dump_config(render_batch_config(template,
            runtime_config=runtime, map_yaml=map_path, time_limit=budget["time_limit_seconds"],
            **budget_kwargs(budget), output_dir=Path(temp))), encoding="utf-8")
        return scientific_settings(load_experiment_config(config_path))


def sample_unfinished_maps(meta: dict, state: dict, count: int | None, seed: int,
                           map_list: Path | None = None, *, retry_provider_refusals: bool = False) -> list[str]:
    """Stable candidate ordering makes sampling reproducible for a given state."""
    unfinished = {row["map"] for row in state["maps"] if row["state"] != "valid"
                  and (retry_provider_refusals or not row.get('attempts')
                       or not row['attempts'][-1].get('resume_blocked'))}
    if map_list is not None:
        if count is not None:
            raise ValueError("--appoint-map-list and --appoint-map-number are mutually exclusive")
        names = yaml.safe_load(map_list.read_text(encoding="utf-8"))
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise ValueError("--appoint-map-list must contain a nonempty YAML list of map filenames")
        if len(set(names)) != len(names):
            raise ValueError("--appoint-map-list contains duplicate maps")
        unknown = set(names) - {item["map"] for item in meta["maps"]}
        if unknown:
            raise ValueError("appointed maps outside the frozen batch: " + ", ".join(sorted(unknown)))
        return [name for name in names if name in unfinished]
    candidates = sorted(item["map"] for item in meta["maps"] if item["map"] in unfinished)
    return random.Random(seed).sample(candidates, min(count, len(candidates)) if count is not None else len(candidates))


def run_batch(args, *, resume: bool, supplied: list[str]) -> int:
    from pbench.experiments.run_config import load_experiment_config
    from pbench.experiments.scheduler import TimingLog, preflight, read_game_folder, run_dynamic_suite

    if resume and not args.suite:
        raise ValueError("resume requires a batch id")
    if args.appoint_map_number is not None and args.appoint_map_number <= 0:
        raise ValueError("--appoint-map-number must be positive")
    sampling_seed = secrets.randbits(63) if args.seed is None else args.seed
    if args.suite and (Path(args.suite).name != args.suite or args.suite in {".", ".."}):
        raise ValueError("batch id must be a single directory name")
    gpu_ids = parse_gpu_spec(args.gpus) if args.gpus else None
    workers = args.n_parallel
    if args.instances_per_gpu is not None:
        if args.instances_per_gpu <= 0 or not gpu_ids:
            raise ValueError("--instances_per_gpu requires --gpus and a positive instance count")
        if any(x.split("=", 1)[0] in {"--n-parallel", "--workers"} for x in supplied):
            raise ValueError("choose --instances_per_gpu or --n-parallel, not both")
        workers = len(gpu_ids) * args.instances_per_gpu
    if workers <= 0 or not math.isfinite(args.job_timeout) or args.job_timeout <= 0:
        raise ValueError("workers and job timeout must be positive and finite")
    if not resume and args.suite:
        raise ValueError("new batch ids are generated automatically; use --name for a label")
    batch_id = args.suite if resume else uuid.uuid4().hex
    suite_dir = ((args.results_root or default_results_root()) / batch_id).expanduser().resolve()
    runtime = (args.runtime_config or DEFAULT_RUNTIME_CONFIG).expanduser().resolve()
    if resume:
        meta = read_meta(suite_dir)
        if not meta or meta.get("batch_version") != 1:
            raise ValueError(f"no composed batch at {suite_dir}")
        template, maps = verify_resume(suite_dir, meta, runtime_config=runtime)
        data_dir = _data_roots(suite_dir)[0]
    else:
        if not all((args.track, args.harness, args.model)):
            raise ValueError("new batches require --track, --harness and --model")
        if suite_dir.exists():
            raise ValueError(f"batch already exists; use resume {batch_id}")
        template, budget, components = compose(args.track, args.harness, args.model)
        maps, selection = select_maps(SPECS_DIR, n=None, seed=None, map_list=args.appoint_map_list)
        if getattr(args, "difficulty", None):
            selection.update(difficulty=args.difficulty, list_name=args.appoint_map_list.name)
        text = dump_config(template)
        # Offline schema validation belongs before registration, including dry-run.
        frozen_config = _resolve_batch_settings(template,
            {"time_limit_seconds": budget["game_time_seconds"], **budget_kwargs(budget)},
            runtime, maps[0].resolve())
        source = source_identity()
        data_dir = data_dir_for(suite_dir)
        meta = {"batch_version": 1, "id": batch_id, "name": args.name, "created_at": now(), "purpose": args.purpose,
                "components": components, "source": source,
                "benchmark_profile": profile_identity(), "host": socket.gethostname(),
                "data_root": path_reference(data_dir, suite_dir),
                "config": frozen_config,
                "time_limit_seconds": budget["game_time_seconds"], **budget_kwargs(budget),
                "maps_selection": selection, "maps": [
                    {"map": p.name, "map_path": path_reference(p, suite_dir),
                     "map_id": yaml.safe_load(p.read_text(encoding="utf-8"))["map_id"]} for p in maps]}
        # Freeze before any model request; an interrupted preflight remains resumable.
        suite_dir.mkdir(parents=True)
        write_meta(suite_dir, meta)
    from pbench.experiments.runtime_control import budget_precheck, RuntimeControl
    budget_check = budget_precheck(meta['config'], args.job_timeout)
    if args.dry_run:
        state = scan_batch(suite_dir, meta)
        print(json.dumps({"batch_id": meta["id"], "dry_run": True,
                          "maps": len(maps), "counts": state["counts"],
                          "budget_precheck": budget_check,
                          "appoint_map_number": args.appoint_map_number, "seed": sampling_seed,
                          "difficulty": getattr(args, "difficulty", None),
                          "appoint_map_list": args.appoint_map_list.name if args.appoint_map_list else None,
                          "scheduled_maps": sample_unfinished_maps(meta, state, args.appoint_map_number, sampling_seed, args.appoint_map_list,
                              retry_provider_refusals=getattr(args, 'retry_provider_refusals', False))}))
        return 0
    api_key = args.api_key or os.environ.get("OPENAI_API_KEY")
    if api_key:
        os.environ["OPENAI_API_KEY"] = api_key
    data_dir = data_dir.absolute()
    with batch_lock(data_dir, confirm_stopped=args.confirm_stopped) as owner:
        write_locator(data_dir, suite_dir, meta["id"])
        if resume:
            roots = _data_roots(suite_dir)
            for name, selected in _saved_selection(suite_dir).items():
                if not _selection_available(name, selected, roots):
                    raise ValueError(f"selected raw data missing for {name}; restore/mount the archive before resuming")
        state = scan_batch(suite_dir, meta)
        remaining = {row["map"] for row in state["maps"] if row["state"] != "valid"}
        if not remaining:
            from pbench.experiments.results import evaluate_batch
            evaluate_batch(suite_dir)
            print(f"{meta['id']}: all {len(maps)} maps valid; nothing to resume")
            return 0
        scheduled = sample_unfinished_maps(meta, state, args.appoint_map_number, sampling_seed, args.appoint_map_list,
            retry_provider_refusals=getattr(args, 'retry_provider_refusals', False))
        if not scheduled:
            scope = (set(yaml.safe_load(args.appoint_map_list.read_text(encoding='utf-8')))
                     if args.appoint_map_list else {row['map'] for row in state['maps']})
            blocked = [row['map'] for row in state['maps'] if row['map'] in scope
                       and row['state'] != 'valid' and row.get('attempts')
                       and row['attempts'][-1].get('resume_blocked')]
            print(json.dumps({"batch_id": meta["id"], "complete": False,
                              "invocation_complete": not blocked, "scheduled_maps": [],
                              "resume_blocked_maps": blocked, "counts": state["counts"]}))
            return 1 if blocked else 0
        print('Wall budget precheck: ' + json.dumps(budget_check), flush=True)
        invocation_id = uuid.uuid4().hex
        owner['invocation_id'] = invocation_id
        control = RuntimeControl(suite_dir, owner, args.job_timeout)
        atomic_write_json(data_dir / 'active.json', owner)
        try:
            problems = preflight(dump_config({"frozen_config": meta["config"]}), runtime, api_key,
                                 gpu_ids=gpu_ids, workers=min(workers, len(scheduled)), runtime_control=control)
            if control.stop_requested() or control.drain_requested():
                raise KeyboardInterrupt
        except KeyboardInterrupt:
            from pbench.experiments.runtime_control import request_control
            if not control.stop_requested() and not control.drain_requested():
                request_control(suite_dir, stop=True)
            print(json.dumps({"batch_id": meta["id"], "preflight_interrupted": True}))
            return 130
        if problems:
            raise ValueError("preflight failed: " + "; ".join(problems))
        invocation_path = suite_dir / "invocations" / f"{invocation_id}.json"
        from pbench.experiments.provenance import public_settings
        loaded_runtime = yaml.safe_load(runtime.read_text(encoding="utf-8"))
        runtime_settings = dict(loaded_runtime.get("runtime", loaded_runtime))
        from pbench.paths import resolve_game_folder
        worker_runtime = dict(runtime_settings)
        if worker_runtime.get("game_folder"):
            worker_runtime["game_folder"] = resolve_game_folder(worker_runtime["game_folder"], config_path=runtime)
        # Machine locations are passed to workers in memory, not frozen into records.
        from pbench.paths import metadata_without_absolute_paths
        runtime_settings.pop("game_folder", None)
        runtime_settings = metadata_without_absolute_paths(runtime_settings)
        invocation = {"id": invocation_id, "batch_id": meta["id"], "started_at": now(),
                      "host": socket.gethostname(), "gpus": gpu_ids,
                      "instances_per_gpu": args.instances_per_gpu, "workers": workers,
                      "runtime_source": runtime.name, "runtime": public_settings(runtime_settings),
                      "job_timeout_seconds": args.job_timeout, "budget_precheck": budget_check,
                      "source": source_identity(), "maps": scheduled,
                      "appoint_map_number": args.appoint_map_number, "seed": sampling_seed,
                      "retry_provider_refusals": getattr(args, 'retry_provider_refusals', False),
                      "difficulty": getattr(args, "difficulty", None),
                      "appoint_map_list": args.appoint_map_list.name if args.appoint_map_list else None}
        atomic_write_json(invocation_path, invocation)
        configs, names, attempts, offsets = [], [], {}, {}
        paths_by_name = {item["map"]: path for item, path in zip(meta["maps"], maps)}
        for name in scheduled:
            map_path = paths_by_name[name]
            parent = data_dir / "maps" / Path(name).stem
            existing = [int(p.name.split("-")[-1]) for root in _data_roots(suite_dir)
                        for p in (root / "maps" / Path(name).stem).glob("attempt-*")]
            number = max(existing, default=0) + 1
            attempt = parent / f"attempt-{number:03d}"
            attempt.mkdir(parents=True)
            run_id = uuid.uuid4().hex
            path = attempt / "attempt.json"
            atomic_write_json(path, {"batch_id": meta["id"], "invocation_id": invocation_id,
                "map": name, "map_path": path_reference(map_path, suite_dir),
                "run_id": run_id})
            atomic_write_json(attempt / "record.json", {"state": "pending", "map": name,
                "run_id": run_id,
                "created_at": now(), "attempt": number})
            configs.append(path)
            names.append(name)
            attempts[name] = attempt
            offsets[name] = number - 1
        timing = TimingLog.resume(data_dir / "timing.json", suite=meta["id"], arm="parallel", workers=workers)
        invocation = {"id": invocation_id, "maps": names,
                      "appoint_map_number": args.appoint_map_number, "seed": sampling_seed}
        timing.payload.setdefault("invocations", []).append(invocation)
        timing.payload.pop("driver_error", None)
        import threading
        guard = threading.Lock()

        def started(name: str, pid: int):
            with guard:
                record = read_json(attempts[name] / "record.json")
                worker = {"pid": pid, "process_started": psutil.Process(pid).create_time()}
                record.update(worker, state="running", host=socket.gethostname(), started_at=now())
                atomic_write_json(attempts[name] / "record.json", record)
                owner["workers"].append(worker)
                atomic_write_json(data_dir / "active.json", owner)

        import time
        start = time.monotonic()

        def finished(entry: dict):
            _finish_attempt(attempts[entry['map']], entry, control=control)

        try:
            entries, aborted, interrupted = run_dynamic_suite(configs, names, workers=workers,
                job_timeout_s=args.job_timeout, game_folder=read_game_folder(runtime), output_dir=data_dir,
                runtime_config_path=runtime, runtime_settings=worker_runtime,
                timing=timing, display_base=args.display_base, console_port_base=args.console_port_base,
                vnc_port_base=args.vnc_port_base, gpu_ids=gpu_ids, attempt_base=offsets, on_job_start=started,
                on_job_finish=finished,
                runtime_control=control)
            if interrupted and not control.stop_requested() and not control.drain_requested():
                from pbench.experiments.runtime_control import request_control
                try:
                    request_control(suite_dir, stop=True)
                except (ValueError, OSError) as exc:
                    print(f'Could not record interrupt control: {exc}', flush=True)
            for entry in entries:
                finished(entry)
        finally:
            # Preserve an explicit operational ending even if a worker was killed
            # before it returned. A missing run_end remains invalid for scoring.
            from pbench.experiments.results import read_last_run_end
            for name, attempt in attempts.items():
                record = read_json(attempt / 'record.json')
                if record.get('state') == 'running' and not process_alive(record):
                    ending = read_last_run_end(attempt)
                    finished({'map': name, 'status': ending.get('stop_reason') or (
                        'interrupted' if control.stop_requested() else 'worker_error'),
                        'run_end_present': bool(ending),
                        'run_dir': str(attempt) if ending else None})
            state = scan_batch(suite_dir, meta)
            timing.finish(time.monotonic() - start, complete=state["complete"])
            valid = {row["map"] for row in state["maps"] if row["state"] == "valid"}
            invocation_complete = set(names) <= valid
            print(json.dumps({"batch_id": meta["id"], "complete": state["complete"],
                              "invocation_complete": invocation_complete,
                              "scheduled_maps": names, "counts": state["counts"]}))
        from pbench.experiments.results import evaluate_batch
        try:
            evaluate_batch(suite_dir, **({} if state['complete'] else {'allow_partial': True}))
        except Exception as exc:
            # Cleanup/stop status is authoritative even if a derived report fails.
            if state['complete'] and not interrupted:
                raise
            print(f'Report generation failed: {type(exc).__name__}: {exc}', flush=True)
        return 130 if interrupted else (1 if aborted or not invocation_complete else 0)
