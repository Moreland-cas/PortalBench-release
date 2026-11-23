"""Isolated worker processes, runtime lanes, and suite failure handling."""
from __future__ import annotations

import concurrent.futures as cf
import json
import math
import multiprocessing
import os
import queue as queue_mod
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import yaml

from pbench.experiments.batch_config import load_batch_snapshot, render_batch_config
from pbench.experiments.supervision import RunIntegrityError, dispatch_stop_reason
from pbench.io import atomic_write_json

SLOT_CLEANUP_ATTEMPTS = 2


def _check_gpus_available(gpu_ids: list[int] | None) -> str | None:
    """Problem string when placement targets GPUs the host does not have.

    Uses nvidia-smi when present; on hosts without it (CI, non-NVIDIA) the
    check is skipped so ``--gpus`` stays harmless everywhere.
    """
    if not gpu_ids or shutil.which("nvidia-smi") is None:
        return None
    try:
        result = subprocess.run(
            ["nvidia-smi", "-L"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    n_gpus = sum(1 for line in result.stdout.splitlines() if line.startswith("GPU "))
    if gpu_ids and max(gpu_ids) >= n_gpus:
        return (
            f"--gpus ids up to {max(gpu_ids)} but nvidia-smi reports only "
            f"{n_gpus} GPU(s); ids must be in 0..{max(0, n_gpus - 1)}"
        )
    return None


@dataclass
class TimingLog:
    """Incrementally persisted per-suite timing file.

    Written atomically after every entry so a driver crash (or Ctrl-C) keeps
    everything already measured; the path is passed explicitly instead of
    being derived from a config directory name.
    """

    path: Path
    payload: dict[str, Any] = field(default_factory=dict)
    _previous_wall_seconds: float | None = field(default=0.0, repr=False)
    _session_started_at: float = field(default_factory=lambda: time.time(), repr=False)
    _session_finished_at: float | None = field(default=None, repr=False)
    _invocation_offset: int = field(default=0, repr=False)

    @classmethod
    def create(
        cls, path: str | Path, *, suite: str, arm: str, workers: int
    ) -> "TimingLog":
        payload = {
            "suite": suite,
            "arm": arm,
            "workers": workers,
            "total_wall_seconds": 0.0,
            "complete": False,
            "runs": [],
        }
        log = cls(path=Path(path), payload=payload)
        payload["first_started_at"] = log._timestamp(log._session_started_at)
        log.flush(0.0)
        return log

    @classmethod
    def resume(
        cls, path: str | Path, *, suite: str, arm: str, workers: int
    ) -> "TimingLog":
        """Continue an existing timing file, keeping the runs history.

        Preserve the current-session meaning of the legacy ``total_wall_seconds``.
        New fields separate cumulative execution from elapsed time including gaps.
        Historical totals/timestamps that cannot be recovered remain unknown.
        """
        path = Path(path)
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                payload = None
            if isinstance(payload, dict) and isinstance(payload.get("runs"), list):
                invocations = payload.get("invocations", [])
                if "cumulative_execution_wall_seconds" in payload:
                    previous = payload["cumulative_execution_wall_seconds"]
                    # A crash leaves only a snapshot, not a final duration.
                    if (payload.get("current_invocation_wall_seconds", 0) > 0
                            and not payload.get("current_invocation_finished_at")):
                        previous = None
                elif invocations and all(
                    isinstance(item.get("total_wall_seconds"), (int, float))
                    for item in invocations
                ):
                    previous = sum(item["total_wall_seconds"] for item in invocations)
                else:
                    previous = None
                if "first_started_at" not in payload:
                    payload["first_started_at"] = (
                        invocations[0].get("started_at") if invocations else None
                    )
                for entry in payload["runs"]:
                    if entry.get("run_dir") and not Path(entry["run_dir"]).is_absolute():
                        entry["run_dir"] = str(path.parent / entry["run_dir"])
                payload.update(
                    {"suite": suite, "arm": arm, "workers": workers, "complete": False}
                )
                log = cls(path=path, payload=payload, _previous_wall_seconds=previous,
                          _invocation_offset=len(invocations))
                log.flush(0.0)
                return log
        return cls.create(path, suite=suite, arm=arm, workers=workers)

    def add(self, entry: dict[str, Any], total_wall_seconds: float) -> None:
        if self.payload.get("invocations"):
            entry["invocation"] = len(self.payload["invocations"]) - 1
        self.payload["runs"].append(entry)
        self.flush(total_wall_seconds)

    def flush(self, total_wall_seconds: float) -> None:
        current = round(total_wall_seconds, 1)
        updated_at = self._session_finished_at if self._session_finished_at is not None else time.time()
        first = self.payload.get("first_started_at")
        try:
            first_epoch = datetime.fromisoformat(first).timestamp() if first else None
        except (TypeError, ValueError):
            first_epoch = None
        self.payload.update({
            "timing_version": 2,
            "total_wall_seconds": current,  # Backwards-compatible current-session alias.
            "current_invocation_wall_seconds": current,
            "cumulative_execution_wall_seconds": (
                None if self._previous_wall_seconds is None
                else round(self._previous_wall_seconds + total_wall_seconds, 1)
            ),
            "elapsed_since_first_start_seconds": (
                None if first_epoch is None else round(max(0.0, updated_at - first_epoch), 1)
            ),
            "current_invocation_started_at": self._timestamp(self._session_started_at),
            "current_invocation_finished_at": (
                None if self._session_finished_at is None else self._timestamp(self._session_finished_at)
            ),
            "timing_updated_at": self._timestamp(updated_at),
        })
        invocations = self.payload.get("invocations", [])
        if len(invocations) > self._invocation_offset:
            invocation = invocations[self._invocation_offset]
            invocation["started_at"] = self.payload["current_invocation_started_at"]
            invocation["total_wall_seconds"] = current
            if self._session_finished_at is not None:
                invocation["finished_at"] = self.payload["current_invocation_finished_at"]
        from copy import deepcopy
        from pbench.paths import relative_reference
        payload = deepcopy(self.payload)
        for entry in payload.get("runs", []):
            if entry.get("run_dir"):
                entry["run_dir"] = relative_reference(entry["run_dir"], self.path.parent)
        atomic_write_json(self.path, payload)

    def finish(self, total_wall_seconds: float, *, complete: bool) -> None:
        if self._session_finished_at is None:
            self._session_finished_at = time.time()
        self.payload["complete"] = complete
        invocations = self.payload.get("invocations", [])
        if len(invocations) > self._invocation_offset:
            invocation = invocations[self._invocation_offset]
            invocation["complete"] = complete
            invocation["total_wall_seconds"] = round(total_wall_seconds, 1)
            if self.payload.get("driver_error"):
                invocation["driver_error"] = self.payload["driver_error"]
        self.flush(total_wall_seconds)

    @staticmethod
    def _timestamp(epoch: float) -> str:
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def read_game_folder(runtime_config_path: str | Path) -> str | None:
    """``runtime.game_folder`` from a runtime YAML, when present."""
    with Path(runtime_config_path).open("r", encoding="utf-8") as stream:
        loaded = yaml.safe_load(stream)
    if not isinstance(loaded, dict):
        return None
    runtime = loaded.get("runtime", loaded)
    if not isinstance(runtime, dict):
        return None
    folder = runtime.get("game_folder")
    from pbench.paths import resolve_game_folder

    return resolve_game_folder(folder, config_path=runtime_config_path)


def _pattern_pids(pattern: str) -> list[int]:
    """PIDs of live processes matching a ``pkill -f``-style pattern."""
    result = subprocess.run(
        ["pgrep", "-f", "--", pattern],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
        timeout=5,
    )
    if result.returncode == 1:
        return []
    if result.returncode != 0:
        raise RuntimeError(f"pgrep failed with exit code {result.returncode}")
    return [int(token) for token in result.stdout.split() if token.isdigit()]


def _await_pattern_death(
    patterns: list[str], timeout_s: float, poll_s: float = 0.1
) -> list[int]:
    """Block until no process matches any pattern; survivors after the deadline.

    SIGKILL delivery is not process death: until the kernel finishes reaping,
    a dying Xvfb still owns the display socket's bind and a dying game still
    owns its netconsole UDP port. Callers must treat the empty list as "safe
    to reuse the lane" and a non-empty list as "lane is wedged".
    """
    deadline = time.monotonic() + float(timeout_s)
    while True:
        alive = [pid for pattern in patterns for pid in _pattern_pids(pattern)]
        if not alive:
            return []
        if time.monotonic() >= deadline:
            return alive
        time.sleep(poll_s)


def recycle_slot(
    game_folder: str | None,
    display: int,
    *,
    netconport: int | None = None,
    process_group: int | None = None,
    x_lock_root: Path = Path("/tmp"),
    death_timeout_s: float = 15.0,
    death_poll_s: float = 0.1,
) -> bool:
    """Return one slot's display to a reusable state after its job ended.

    Scoped to THIS lane only: the Xvfb on its exact display and the game it
    launched (identified by the lane's ``-netconport`` value, which appears in
    the game's command line). Never pattern-match the shared game install
    path here — with a dynamic pool, every lane's game shares it, and a
    game-folder pkill from one lane's recycle kills the maps currently
    running on all other lanes (observed as a cascade of BrokenPipeError
    run_end records).

    Synchronous by contract: ``pkill -9`` returns when the signal is
    *delivered*, not when the process is gone. A still-dying Xvfb keeps the
    bind on ``/tmp/.X11-unix/X{n}`` (unlinking the path does not help — the
    next Xvfb loses the bind race with EADDRINUSE and dies with "server
    already running"), and a still-dying game keeps the netconsole UDP port
    (the port shim silently rebinds it elsewhere, stranding the next job's
    console for its full connect timeout). So: kill, wait until every
    matching process is confirmed dead, and only then remove the lock files
    the SIGKILLed Xvfb could not clean up itself (only ever for displays
    this driver allocated).

    Returns True when the lane is reusable. False means something survived
    SIGKILL for the whole grace window (typically a D-state process); the
    caller must keep such a lane out of the pool instead of feeding it the
    next map (see docs/installation.md §2.11 for the incident this fixes).
    """
    patterns = [rf"Xvfb :{int(display)}([[:space:]]|$)"]
    if netconport is not None:
        patterns.append(rf"-netconport {int(netconport)}([[:space:]]|$)")
    try:
        for pattern in patterns:
            result = subprocess.run(
                ["pkill", "-9", *(["-g", str(process_group)] if process_group is not None else []),
                 "-f", "--", pattern],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=False, timeout=5,
            )
            if result.returncode not in (0, 1):
                raise RuntimeError(f"pkill failed with exit code {result.returncode}")
        survivors = _await_pattern_death(patterns, death_timeout_s, death_poll_s)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        print(f"recycle failed on display :{display}: {exc}; locks retained", flush=True)
        return False
    if survivors:
        print(
            f"recycle: pids {survivors} on display :{display} survived SIGKILL "
            f"for {death_timeout_s:g}s (D-state?); locks left in place, lane "
            "must not be reused",
            flush=True,
        )
        return False
    for stale in (
        x_lock_root / f".X{int(display)}-lock",
        x_lock_root / ".X11-unix" / f"X{int(display)}",
    ):
        try:
            stale.unlink()
        except (FileNotFoundError, OSError):
            pass
    return True


@dataclass(frozen=True)
class SuiteJob:
    """Picklable unit of work for one spawn worker."""

    config_path: str
    map_name: str
    rank: int
    xvfb_display_id: int
    portal_netconport: int
    vnc_server_port: int
    gpu: int | None = None
    runtime_config_path: str | None = None
    runtime_settings: dict[str, Any] | None = None


def _entry_from_summary(job: SuiteJob, summary: dict[str, Any], error: str | None) -> dict[str, Any]:
    log_path = summary.get("log_path")
    status = summary.get("stop_reason") or summary.get("status")
    return {
        "config": Path(job.config_path).name,
        "map": job.map_name,
        "run_dir": str(Path(log_path).parent) if log_path else None,
        "status": status if status else "worker_error",
        "completed": bool(summary.get("completed")),
        "run_end_present": bool(summary),
        "wall_elapsed_seconds": summary.get("wall_elapsed_seconds"),
        "model_api_seconds": summary.get("model_api_seconds"),
        "model_call_count": summary.get("model_call_count"),
        "error": error,
        "error_category": (summary["error"].get("category")
                           if isinstance(summary.get("error"), dict) else None),
        "persistence_error": summary.get("persistence_error"),
        "finalization_error": summary.get("finalization_error"),
        "batch": None,
        "display": job.xvfb_display_id,
        "returncode": None,
    }


def _run_job(job: SuiteJob) -> dict[str, Any]:
    """Worker body: one map on one isolated runtime (spawn process).

    Always returns a timing entry instead of raising, so one map's crash
    cannot take the batch's results with it. All experiment error handling
    lives in ``run_experiment`` (it classifies, persists ``run_end``, and
    never lets ``fail()`` mask the original exception); this wrapper only
    transports the terminal state back to the driver. The runtime is closed
    here in ``finally`` — except when the worker is abandoned by a batch
    deadline, in which case the driver cleans up.
    """
    from pbench.experiments.run_config import load_experiment_config
    from pbench.experiments.runner import run_experiment
    from pbench.experiments.runtime_factory import load_yaml_mapping, to_namespace
    from pbench.env import parallel

    slot = parallel.ParallelPortalSlot(
        rank=job.rank,
        xvfb_display_id=job.xvfb_display_id,
        portal_netconport=job.portal_netconport,
        vnc_server_port=job.vnc_server_port,
        enable_vnc_server=False,
        gpu=job.gpu,
    )
    runtime = None
    phase = "config"
    try:
        from pbench.paths import resolve_game_folder

        config = load_experiment_config(job.config_path)
        runtime_path = Path(job.runtime_config_path or config.runtime_config)
        loaded = job.runtime_settings if job.runtime_settings is not None else load_yaml_mapping(runtime_path)
        runtime_mapping = dict(loaded.get("runtime", loaded))
        if runtime_mapping.get("game_folder"):
            runtime_mapping["game_folder"] = resolve_game_folder(
                runtime_mapping["game_folder"], config_path=runtime_path
            )
        phase = "runtime"
        runtime = parallel.make_runtime(to_namespace(runtime_mapping), slot)()
        phase = "experiment"
        summary = run_experiment(runtime, config)
        return _entry_from_summary(job, summary, error=None)
    except BaseException as exc:
        summary = getattr(exc, "pbench_run_summary", None) or {}
        error = f"{type(exc).__name__}: {exc}"
        persistence_error = getattr(exc, "pbench_persistence_error", None)
        if summary:
            entry = _entry_from_summary(job, summary, error=error)
            if persistence_error:
                entry["persistence_error"] = persistence_error
            return entry
        status = "worker_error"
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            status = "interrupted"
        elif phase == "config" and isinstance(exc, (ValueError, TypeError, OSError, yaml.YAMLError)):
            status = "config_error"
        elif phase == "runtime" and isinstance(exc, (ValueError, TypeError, FileNotFoundError, PermissionError)):
            status = "setup_error"
        return {**_error_entry(job, status, error), "failure_phase": phase,
                "persistence_error": persistence_error,
                "failure_scope": "batch" if isinstance(exc, RunIntegrityError) else "map"}
    finally:
        if runtime is not None:
            try:
                runtime.close()
            except Exception as close_exc:
                print(f"[w{job.rank}] runtime.close() failed: {close_exc}", flush=True)


def _error_entry(job: SuiteJob, status: str, error: str) -> dict[str, Any]:
    return {
        "config": Path(job.config_path).name,
        "map": job.map_name,
        "run_dir": None,
        "status": status,
        "completed": False,
        "run_end_present": False,
        "wall_elapsed_seconds": None,
        "model_api_seconds": None,
        "model_call_count": None,
        "error": error,
        "batch": None,
        "display": job.xvfb_display_id,
        "returncode": None,
    }


def _ping_model_settings(
    template: dict[str, Any],
    *,
    runtime_config: Path,
) -> dict[str, Any]:
    """Model settings for the connectivity ping, rendered through the exact
    same rendering path as the actual per-map configs, so the ping
    provably targets the endpoint the suite will actually call."""
    if "frozen_config" in template:
        return template["frozen_config"]["agent"]["settings"]["model"]
    config = render_batch_config(
        template,
        runtime_config=runtime_config,
        map_yaml=Path("unused.yaml"),
        time_limit=1,
        max_model_calls=1,
        output_dir=Path("unused"),
    )
    from pbench.harnesses.common.model_settings import resolve_model_settings
    return resolve_model_settings(config.get("agent_model") or {})


def preflight(
    template_text: str,
    runtime_config: Path,
    api_key: str | None,
    gpu_ids: list[int] | None = None,
    *,
    workers: int = 1,
    runtime_control=None,
) -> list[str]:
    """Fail-fast checks; a non-empty return means do not start the batch.

    The model connectivity ping targets the effective endpoint — the
    frozen batch settings through the same rendering path as the workers.
    """
    from pbench.env.parallel import assert_spawnable_interpreter

    def cancelled():
        return runtime_control is not None and (
            runtime_control.stop_requested()
            or getattr(runtime_control, 'drain_requested', lambda: False)())

    if cancelled():
        raise KeyboardInterrupt("user requested stop during preflight")

    problems: list[str] = []
    try:
        assert_spawnable_interpreter()
    except RuntimeError as exc:
        problems.append(str(exc))
    if os.environ.get("LD_LIBRARY_PATH"):
        print(
            "Warning: LD_LIBRARY_PATH is set; if spawn workers fail, relaunch "
            "with `env -u LD_LIBRARY_PATH python -m pbench.cli.run_suite ...`",
            flush=True,
        )
    for tool in ("Xvfb", "xdpyinfo", "xdotool", "pkill", "pgrep"):
        if shutil.which(tool) is None:
            problems.append(f"required tool not found on PATH: {tool}")
    if not runtime_config.is_file():
        problems.append(f"runtime config not found: {runtime_config}")
        return problems
    game_folder = None
    try:
        game_folder = read_game_folder(runtime_config)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        problems.append(f"cannot read runtime config {runtime_config}: {exc}")
    if not game_folder:
        problems.append("game_folder is required for managed parallel launches")
    elif not Path(game_folder).is_dir():
        problems.append(f"game_folder does not exist: {game_folder}")
    else:
        from pbench.env.launch_checks import validate_launcher
        try:
            validate_launcher(game_folder)
        except (OSError, ValueError) as exc:
            problems.append(str(exc))
    if workers > 1:
        from pbench.env.launch_checks import validate_port_shim
        try:
            validate_port_shim()
        except (OSError, ValueError) as exc:
            problems.append(str(exc))

    gpu_problem = _check_gpus_available(gpu_ids)
    if gpu_problem:
        problems.append(gpu_problem)
    if game_folder and gpu_ids and not problems:
        from pbench.env.launch_checks import check_gpu_placement
        for gpu in gpu_ids:
            if cancelled():
                raise KeyboardInterrupt("user requested stop during GPU preflight")
            try:
                check_gpu_placement(game_folder, gpu)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                problems.append(str(exc))
                break

    if cancelled():
        raise KeyboardInterrupt("user requested stop during preflight")

    try:
        template = load_batch_snapshot(template_text)
    except ValueError as exc:
        problems.append(f"template rejected: {exc}")
        return problems
    model_cfg = _ping_model_settings(template, runtime_config=runtime_config)
    if not model_cfg.get("name"):
        problems.append(
            "no model to ping: batch configuration must define agent_model.name"
        )
        return problems
    # The random policy never talks to a model endpoint, so there is nothing
    # to ping (and no API key requirement); it runs entirely in-process.
    if model_cfg.get("random") or str(model_cfg.get("name") or "").startswith("random"):
        return problems
    if problems:
        return problems  # Do not spend a model request on a broken launch environment.
    try:
        from pbench.harnesses.common.model_settings import model_request_kwargs
        ping_kwargs = model_request_kwargs(model_cfg)
        ping_kwargs["api_key"] = api_key
        # Keep the exact frozen request settings. An outer watchdog bounds
        # connectivity diagnostics separately from the actual game jobs.
        from pbench.env.processes import run_spawn_jobs
        run_spawn_jobs(_model_ping, [ping_kwargs], max_workers=1,
                       timeout_s=min(ping_kwargs["total_timeout_s"], 60.0),
                       stop_requested=cancelled if runtime_control is not None else None)
    except Exception as exc:
        hint = " (set --api-key or OPENAI_API_KEY)" if not api_key else ""
        problems.append(f"model API ping failed: {type(exc).__name__}: {exc}{hint}")
    return problems


def _model_ping(kwargs):
    from pbench.harnesses.common.model_client import call_llm
    call_llm(
        system_prompt="You output JSON only.",
        user_prompt='Reply with {"ok": true}.',
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}},
                       "required": ["ok"], "additionalProperties": False},
        **kwargs,
    )


def _spawn_context():
    """Spawn context for per-map worker processes (patchable in tests)."""
    return multiprocessing.get_context("spawn")


def _run_job_entrypoint(job: SuiteJob, result_queue, ready) -> None:
    """Spawn-process body: run one job, put its entry on the queue, exit.

    ``setsid`` puts the worker (and the game/Xvfb it spawns) in its own
    process group so the driver's per-job watchdog can ``killpg`` everything
    at once instead of relying on the game dying first to unblock the worker.
    """
    try:
        os.setsid()
        ready.set()
        from pbench.live_status import worker_status, update_live
        with worker_status(job.config_path):
            try:
                entry = _run_job(job)
                update_live(phase='finished', force=True, terminal_status=entry.get('status'))
            except BaseException:
                update_live(phase='finished', force=True, terminal_status='worker_error')
                raise
    except BaseException as exc:  # _run_job already transports; belt and braces
        entry = _error_entry(job, "worker_error", f"entrypoint: {type(exc).__name__}: {exc}")
    try:
        result_queue.put(entry)
    except Exception:
        pass


def _drain_result(proc, result_queue, timeout_s: float, job: SuiteJob, *,
                  runtime_control=None, started_monotonic: float | None = None) -> dict[str, Any]:
    """Collect one job's result, with per-job watchdog semantics.

    Poll in short slices instead of one blocking get: a hard-crashed worker
    (OOM/segfault) is then noticed as ``worker_error`` immediately rather
    than after the full deadline. The deadline expiring yields ``job_timeout``
    (the caller killpgs the worker afterwards).
    """
    deadline = time.monotonic() + float(timeout_s)
    warned_timeout = None
    while True:
        if runtime_control is not None:
            if runtime_control.stop_requested():
                try:
                    return result_queue.get_nowait()
                except queue_mod.Empty:
                    return _error_entry(job, 'interrupted', 'user requested batch stop')
            limit = runtime_control.job_timeout()
            deadline = started_monotonic + limit
            if time.monotonic() - started_monotonic >= .8 * limit and warned_timeout != limit:
                print(f'Wall deadline warning: {job.map_name} has used 80% of {limit:g}s; '
                      'inspect progress and extend explicitly if appropriate.', flush=True)
                warned_timeout = limit
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            try:
                return result_queue.get_nowait()
            except queue_mod.Empty:
                return _error_entry(
                    job, "job_timeout", f"did not finish within {float(runtime_control.job_timeout() if runtime_control else timeout_s):g}s"
                )
        try:
            return result_queue.get(timeout=min(remaining, 5.0))
        except queue_mod.Empty:
            # The driver can stop/kill a worker while get() is blocked.
            # Recheck control before classifying that death as a crash.
            if runtime_control is not None and runtime_control.stop_requested():
                return _error_entry(job, 'interrupted', 'user requested batch stop')
            if not proc.is_alive():
                try:
                    return result_queue.get(timeout=2.0)
                except queue_mod.Empty:
                    if runtime_control is not None and runtime_control.stop_requested():
                        return _error_entry(job, 'interrupted', 'user requested batch stop')
                    # exitcode distinguishes how the worker died: negative is
                    # a signal (-9 SIGKILL incl. OOM-kill, -11 SIGSEGV),
                    # positive is a clean os._exit/return code.
                    return _error_entry(
                        job,
                        "worker_error",
                        "worker process died without returning a result "
                        f"(exitcode={getattr(proc, 'exitcode', 'unknown')})",
                    )


def _terminate_worker(proc) -> None:
    """Kill descendants only when the worker owns its process group."""
    if not proc.pid or not proc.is_alive():
        return
    try:
        pgid = os.getpgid(proc.pid)
        if pgid == proc.pid and pgid != os.getpgrp():
            os.killpg(pgid, signal.SIGKILL)
            return
    except (AttributeError, OSError):
        pass
    try:
        if proc.is_alive():
            proc.terminate()
    except OSError as exc:
        print(f"worker termination failed for pid {proc.pid}: {exc}", flush=True)


def _kill_live(live_procs: dict[int, multiprocessing.Process], lock: threading.Lock) -> None:
    """SIGKILL the process group of every running worker (Ctrl-C path)."""
    with lock:
        procs = list(live_procs.values())
    for proc in procs:
        _terminate_worker(proc)


def run_dynamic_suite(
    config_paths: list[Path],
    map_names: list[str],
    *,
    workers: int,
    job_timeout_s: float,
    game_folder: str | None,
    output_dir: Path,
    timing: TimingLog,
    display_base: int,
    console_port_base: int,
    vnc_port_base: int,
    attempt_base: dict[str, int] | None = None,
    gpu_ids: list[int] | None = None,
    on_job_start: Callable[[str, int], None] | None = None,
    on_job_finish: Callable[[dict[str, Any]], None] | None = None,
    runtime_config_path: Path | None = None,
    runtime_settings: dict[str, Any] | None = None,
    runtime_control=None,
) -> tuple[list[dict[str, Any]], bool, bool]:
    """Dynamic slot pool: N resource lanes, refill on completion.

    ``workers`` display/console-port lanes are allocated once (capped by the
    number of maps); every map runs as its own fresh spawn process holding
    one lane, and the lane returns to the free pool the moment its map
    finishes — no per-batch barrier waiting for the slowest map. Failed maps
    are recorded and moved past, never requeued in-session; only explicit
    shared service, integrity or bookkeeping failures stop new launches. A
    fresh process per map matches the validated serial semantics: the game's
    teardown segfault mess dies with the process instead of poisoning the
    next experiment in a reused worker. ``attempt_base`` offsets the recorded
    attempt number per map, so batch resumes continue the count from
    prior sessions.

    A lane whose worker/Xvfb/game survive bounded cleanup is poisoned —
    removed from the pool for the rest of the suite instead of feeding it
    maps that would each burn a console-connect timeout (see
    docs/installation.md §2.11); the suite aborts only when every lane
    is gone.

    """
    from pbench.env import parallel

    if not config_paths or len(config_paths) != len(map_names):
        raise ValueError("suite requires nonempty, equally sized configs and maps")
    if workers < 1 or not math.isfinite(job_timeout_s) or job_timeout_s <= 0:
        raise ValueError("workers and finite job timeout must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)
    timing.payload.pop("dispatch_stop_reason", None)
    lanes = max(1, min(int(workers), len(config_paths)))
    with parallel.reserve_parallel_slots(
        lanes,
        start_display=display_base,
        start_console_port=console_port_base,
        vnc_server_port_base=vnc_port_base,
        gpu_ids=gpu_ids,
    ) as slots:
        offsets = attempt_base or {}
        free_slots: queue_mod.Queue = queue_mod.Queue()
        poisoned_slots: set[int] = set()
        for slot in slots:
            free_slots.put(slot)
        timing.payload["capacity"] = {
            "target_lanes": lanes, "usable_lanes": lanes, "quarantined_slots": [],
        }
        print(
            f"[parallel {time.strftime('%H:%M:%S')}] {len(slots)} lanes: "
            + ", ".join(
                f"lane {s.rank} display :{s.xvfb_display_id} console {s.portal_netconport}"
                + (f" gpu {s.gpu}" if s.gpu is not None else "")
                for s in slots
            ),
            flush=True,
        )

        entries: list[dict[str, Any]] = []
        aborted = False
        abort_event = threading.Event()
        live_procs: dict[int, multiprocessing.Process] = {}
        lock = threading.Lock()
        overall_start = time.monotonic()
        spawn_context = _spawn_context()

        def dispatch_closed():
            return runtime_control is not None and (
                runtime_control.stop_requested()
                or getattr(runtime_control, 'drain_requested', lambda: False)())

        def acquire_slot():
            """Block for a free lane; None once aborted or every lane is poisoned.

            The 1s poll keeps launch threads responsive to abort_event instead of
            parking forever on an empty queue when poisoned lanes have shrunk —
            or emptied — the pool.
            """
            nonlocal aborted
            while True:
                if abort_event.is_set() or dispatch_closed():
                    return None
                try:
                    return free_slots.get(timeout=1.0)
                except queue_mod.Empty:
                    with lock:
                        exhausted = len(poisoned_slots) >= lanes
                    if exhausted:
                        print(
                            "aborting suite: every lane poisoned (lane resources "
                            "survived SIGKILL; look for D-state processes)",
                            flush=True,
                        )
                        abort_event.set()
                        aborted = True
                        return None

        def launch(config_path: Path, map_name: str, attempt: int) -> dict[str, Any] | None:
            """One map on one lane; blocks in the driver thread only."""
            if abort_event.is_set() or dispatch_closed():
                return None
            slot = acquire_slot()
            if slot is None:
                return None  # suite aborted (or the pool is exhausted)
            started_monotonic = time.monotonic()
            started_at = time.strftime("%H:%M:%S")
            job = SuiteJob(
                config_path=str(config_path),
                map_name=map_name,
                rank=slot.rank,
                xvfb_display_id=slot.xvfb_display_id,
                portal_netconport=slot.portal_netconport,
                vnc_server_port=slot.vnc_server_port,
                gpu=slot.gpu,
                runtime_config_path=str(runtime_config_path) if runtime_config_path else None,
                runtime_settings=runtime_settings,
            )
            proc = None
            ready = None
            result_queue = None
            entry = None
            driver_failure = None
            cleanup_error = None
            reusable = False
            cleanup_attempts = 0
            try:
                result_queue = spawn_context.Queue()
                ready = spawn_context.Event()
                proc = spawn_context.Process(target=_run_job_entrypoint, args=(job, result_queue, ready))
                with lock:
                    if abort_event.is_set() or dispatch_closed():
                        return None
                    proc.start()
                    live_procs[proc.pid] = proc
                if on_job_start is not None:
                    try:
                        on_job_start(map_name, proc.pid)
                    except Exception as exc:
                        driver_failure = exc
                        abort_event.set()
                        raise
                deadline = time.monotonic() + min(30.0, job_timeout_s)
                while not ready.wait(timeout=0.1):
                    if not proc.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError(f"worker isolation startup failed: {map_name}")
                remaining = max(0.0, job_timeout_s - (time.monotonic() - started_monotonic))
                entry = _drain_result(proc, result_queue, remaining, job, **(
                    {'runtime_control': runtime_control, 'started_monotonic': started_monotonic}
                    if runtime_control is not None else {}))
            except Exception as exc:
                entry = _error_entry(job, "worker_error", f"{type(exc).__name__}: {exc}")
                if driver_failure is not None:
                    entry["failure_scope"] = "batch"
            finally:
                for cleanup_attempts in range(1, SLOT_CLEANUP_ATTEMPTS + 1):
                    try:
                        if proc is not None and proc.pid:
                            _terminate_worker(proc)
                            proc.join(timeout=10)
                            if proc.is_alive():
                                proc.kill()
                                proc.join(timeout=5)
                            if proc.is_alive():
                                raise RuntimeError(f"worker {proc.pid} survived termination")
                        # Before readiness the worker has not spawned resources.
                        # Once ready, restrict signals to its isolated group;
                        # a foreign process on the same display/port is retained.
                        reusable = (True if ready is None or not ready.is_set() else
                                    recycle_slot(game_folder, slot.xvfb_display_id,
                                                 netconport=slot.portal_netconport, process_group=proc.pid))
                        if reusable:
                            cleanup_error = None
                            break
                        cleanup_error = "slot resources survived cleanup; locks retained"
                    except Exception as exc:
                        cleanup_error = f"{type(exc).__name__}: {exc}"
                        reusable = False
                with lock:
                    if proc is not None and reusable:
                        live_procs.pop(proc.pid, None)
                if result_queue is not None:
                    try:
                        result_queue.close()
                        result_queue.cancel_join_thread()
                    except Exception as exc:
                        # The private queue owns no GPU/display/port resources.
                        # A queue close failure cannot invalidate a clean lane.
                        if entry is not None:
                            entry["queue_cleanup_error"] = f"{type(exc).__name__}: {exc}"
                if reusable:
                    free_slots.put(slot)
                else:
                    with lock:
                        poisoned_slots.add(slot.rank)
                        remaining_lanes = lanes - len(poisoned_slots)
                        if remaining_lanes == 0:
                            abort_event.set()
                    print(f"capacity degraded: lane {slot.rank} gpu {slot.gpu} quarantined "
                          f"after {cleanup_attempts} cleanup attempts; "
                          f"{remaining_lanes}/{lanes} lanes usable: {cleanup_error}", flush=True)
            if entry is None:
                entry = _error_entry(job, "worker_error", "worker returned no result")
            entry["map"] = map_name
            entry["attempt"] = attempt
            entry["batch"] = None
            entry["display"] = slot.xvfb_display_id
            entry["gpu"] = slot.gpu
            entry["slot"] = slot.rank
            entry["slot_reusable"] = reusable
            entry["cleanup_attempts"] = cleanup_attempts
            if cleanup_error is not None:
                entry["cleanup_error"] = cleanup_error
            entry["slot_started_at"] = started_at
            entry["slot_wall_seconds"] = round(time.monotonic() - started_monotonic, 1)
            if timing.payload.get('invocations'):
                entry['invocation'] = len(timing.payload['invocations']) - 1
            if on_job_finish is not None:
                try:
                    on_job_finish(entry)
                except Exception as exc:
                    entry["persistence_error"] = f"{type(exc).__name__}: {exc}"
            return entry

        pool = cf.ThreadPoolExecutor(max_workers=lanes)
        pending = iter(zip(config_paths, map_names))
        futures: dict[cf.Future, tuple[Path, str]] = {}

        def submit_next():
            if runtime_control is not None and runtime_control.stop_requested():
                abort_event.set()
            if abort_event.is_set() or dispatch_closed():
                return
            pair = next(pending, None)
            if pair is not None:
                config, name = pair
                futures[pool.submit(launch, config, name, offsets.get(name, 0) + 1)] = pair

        try:
            for _ in range(lanes):
                submit_next()
            while futures:
                if runtime_control is not None and runtime_control.stop_requested():
                    raise KeyboardInterrupt
                done, _ = cf.wait(list(futures), timeout=1.0, return_when=cf.FIRST_COMPLETED)
                for future in done:
                    config, map_name = futures.pop(future)
                    entry = future.result()
                    if entry is None:
                        continue  # lane never started after abort
                    entries.append(entry)
                    with lock:
                        timing.payload["capacity"] = {
                            "target_lanes": lanes,
                            "usable_lanes": lanes - len(poisoned_slots),
                            "quarantined_slots": [
                                {"slot": s.rank, "gpu": s.gpu, "display": s.xvfb_display_id}
                                for s in slots if s.rank in poisoned_slots
                            ],
                        }
                    reason = dispatch_stop_reason(entry)
                    if reason:
                        abort_event.set()
                        aborted = True
                        timing.payload.setdefault("dispatch_stop_reason", reason)
                        print(f"stopping new dispatch; active maps will finish: {reason}", flush=True)
                    try:
                        timing.add(entry, time.monotonic() - overall_start)
                    except Exception as exc:
                        # Persistence failure closes dispatch, but a broken
                        # timing file must not destroy healthy worker evidence.
                        abort_event.set()
                        aborted = True
                        error = f"{type(exc).__name__}: {exc}"
                        if not any(saved is entry for saved in timing.payload["runs"]):
                            timing.payload["runs"].append(entry)
                        timing.payload["driver_error"] = error
                        timing.payload.setdefault("dispatch_stop_reason", f"timing persistence failed: {error}")
                        print(f"timing persistence failed; draining active maps: {error}", flush=True)
                    print(
                        f"[parallel {time.strftime('%H:%M:%S')}] {map_name} "
                        f"attempt {entry['attempt']} lane {entry['display']} status={entry['status']} "
                        f"({entry['slot_wall_seconds']}s on lane)",
                        flush=True,
                    )
                for _ in done:
                    submit_next()
            stopping = dispatch_closed()
            return entries, aborted or abort_event.is_set() or bool(poisoned_slots), stopping
        except KeyboardInterrupt:
            abort_event.set()
            _kill_live(live_procs, lock)
            pool.shutdown(wait=False, cancel_futures=True)
            return entries, aborted, True
        except Exception as exc:
            abort_event.set()
            _kill_live(live_procs, lock)
            print(f"suite driver failed: {type(exc).__name__}: {exc}", flush=True)
            timing.payload["driver_error"] = f"{type(exc).__name__}: {exc}"
            return entries, True, False
        finally:
            if abort_event.is_set():
                for future in futures:
                    future.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
            for future in futures:
                if not future.cancelled():
                    try:
                        entry = future.result()
                        if entry is not None:
                            entries.append(entry)
                            timing.payload["runs"].append(entry)
                    except Exception:
                        pass
