"""Bounded spawn jobs with explicit process ownership and hard cancellation."""
from __future__ import annotations

import math
import multiprocessing
from multiprocessing.connection import wait
import os
import pickle
import signal
import time


def _entry(worker, job, sender, ready):
    try:
        if os.name != "nt":
            os.setsid()
        ready.set()
        try:
            payload = (True, worker(job))
        except BaseException as exc:
            payload = (False, exc)
        try:
            encoded = pickle.dumps(payload)
            if not payload[0]:
                # Some SDK exceptions pickle but cannot be reconstructed
                # because their constructors require keyword-only arguments.
                pickle.loads(encoded)
        except Exception as exc:
            detail = (f"{type(payload[1]).__name__}: {payload[1]}" if not payload[0]
                      else f"worker result serialization failed: {exc}")
            encoded = pickle.dumps((False, RuntimeError(detail)))
        sender.send_bytes(encoded)
    finally:
        sender.close()


def _stop(proc, ready):
    try:
        pid = proc.pid
    except ValueError:
        return  # Already closed before an interrupt reached the caller.
    if pid is None:
        return
    if os.name != "nt" and ready.is_set():
        try:
            # The readiness handshake proves that setsid succeeded. Kill the
            # group even if the leader exited but left descendants behind.
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif proc.is_alive():
        if os.name == "nt":
            import psutil
            try:
                children = psutil.Process(proc.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                children = []
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
        proc.kill()
    proc.join(timeout=5)
    if proc.is_alive():
        proc.kill()
        proc.join(timeout=5)
    if proc.is_alive():
        raise RuntimeError(f"worker {proc.pid} survived termination")
    proc.close()


def run_spawn_jobs(worker, jobs, *, max_workers=None, timeout_s=None, stop_requested=None):
    """Return results in input order; terminate active jobs before raising.

    A fresh process per job avoids private ProcessPoolExecutor internals and
    gives each Linux job its own process group, including any game it starts.
    """
    if timeout_s is not None and (not math.isfinite(timeout_s) or timeout_s <= 0):
        raise ValueError("timeout must be positive and finite")
    if max_workers is not None and (isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1):
        raise ValueError("max_workers must be a positive integer")
    jobs = list(jobs)
    if not jobs:
        return []
    limit = min(max_workers or os.cpu_count() or 1, len(jobs))
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    ctx = multiprocessing.get_context("spawn")
    results = [None] * len(jobs)
    active = {}
    next_index = completed = 0
    try:
        while completed < len(jobs):
            if stop_requested is not None and stop_requested():
                raise KeyboardInterrupt("user requested stop")
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"parallel jobs exceeded the {timeout_s:g}s budget: {len(jobs)-completed} unfinished")
            while len(active) < limit and next_index < len(jobs):
                receiver, sender = ctx.Pipe(duplex=False)
                ready = ctx.Event()
                proc = ctx.Process(target=_entry, args=(worker, jobs[next_index], sender, ready))
                active[receiver] = (proc, ready, next_index)
                try:
                    proc.start()
                finally:
                    sender.close()
                next_index += 1
            remaining = .1 if deadline is None else max(0, min(.1, deadline - time.monotonic()))
            for receiver in wait(list(active), timeout=remaining):
                proc, ready, index = active[receiver]
                try:
                    ok, value = pickle.loads(receiver.recv_bytes())
                except EOFError as exc:
                    raise RuntimeError(f"worker {proc.pid} died without returning a result") from exc
                if not ok:
                    raise value
                results[index] = value
                _stop(proc, ready)
                receiver.close()
                del active[receiver]
                completed += 1
        return results
    finally:
        # Attempt every cleanup even if one process cannot be reaped.
        errors = []
        for receiver, (proc, ready, _) in active.items():
            try:
                _stop(proc, ready)
            except Exception as exc:
                errors.append(exc)
            finally:
                receiver.close()
        if errors:
            raise RuntimeError(f"parallel worker cleanup failed: {errors}")
