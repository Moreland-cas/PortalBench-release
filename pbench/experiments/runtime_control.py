"""Local invocation controls; scientific settings and frozen invocation stay immutable."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import math
from pathlib import Path
import socket
import time
import threading

import psutil

from pbench.io import atomic_write_json, load_json


def process_alive(record: dict) -> bool:
    try:
        proc = psutil.Process(record['pid'])
        return (abs(proc.create_time() - record['process_started']) < .01
                and proc.status() != psutil.STATUS_ZOMBIE)
    except (psutil.NoSuchProcess, KeyError):
        return False
    except psutil.AccessDenied:
        return True  # Cannot prove it stopped; never take over its resources.


def control_path(directory: Path, invocation_id: str) -> Path:
    if not invocation_id or Path(invocation_id).name != invocation_id or invocation_id in {'.', '..'}:
        raise ValueError('invalid invocation id')
    return directory / 'runtime-controls' / f'{invocation_id}.json'


def _identity(owner: dict) -> dict:
    try:
        return {key: owner[key] for key in ('host', 'pid', 'process_started', 'invocation_id')}
    except (KeyError, TypeError) as exc:
        raise ValueError('incomplete runtime control identity') from exc


def load_control(path: Path) -> dict:
    """Reject damaged controls before either displaying or updating them."""
    data = load_json(path)
    _identity(data)
    timeout = data.get('job_timeout_seconds')
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError('invalid control job timeout')
    if not isinstance(data.get('stop_requested'), bool):
        raise ValueError('invalid control stop flag')
    if not isinstance(data.get('drain_requested', False), bool):
        raise ValueError('invalid control drain flag')
    if data.get('stop_reason') is not None and not isinstance(data['stop_reason'], str):
        raise ValueError('invalid control stop reason')
    started = data.get('started_at')
    if not isinstance(started, str):
        raise ValueError('invalid control start timestamp')
    try:
        timestamp = datetime.fromisoformat(started)
    except ValueError as exc:
        raise ValueError('invalid control start timestamp') from exc
    if timestamp.tzinfo is None:
        raise ValueError('control start timestamp must include timezone')
    if not isinstance(data.get('history'), list):
        raise ValueError('invalid control history')
    return data


class RuntimeControl:
    """Read a small atomic file at scheduler poll boundaries, never in the model path."""
    def __init__(self, directory: Path, owner: dict, timeout: float):
        self.path = control_path(directory, owner['invocation_id'])
        self.identity = _identity(owner)
        self.timeout = timeout
        self.stopping = False
        self.draining = False
        self.lock = threading.Lock()
        atomic_write_json(self.path, {**self.identity, 'job_timeout_seconds': timeout,
                          'stop_requested': False, 'drain_requested': False, 'stop_reason': None,
                          'started_at': datetime.now(timezone.utc).isoformat(),
                          'history': []})

    def refresh(self) -> None:
        try:
            data = load_control(self.path)
        except (OSError, ValueError):
            return  # A damaged control cannot shorten a deadline or kill a job.
        if any(data.get(key) != value for key, value in self.identity.items()):
            return
        with self.lock:
            value = data.get('job_timeout_seconds')
            if isinstance(value, (int, float)) and math.isfinite(value):
                self.timeout = max(self.timeout, value)
            self.stopping |= data.get('stop_requested') is True
            self.draining |= data.get('drain_requested') is True

    def job_timeout(self) -> float:
        self.refresh()
        return self.timeout

    def stop_requested(self) -> bool:
        self.refresh()
        return self.stopping

    def drain_requested(self) -> bool:
        """Stop dispatching maps while allowing already launched workers to finish."""
        self.refresh()
        return self.draining


@contextmanager
def _writer_lock(path: Path):
    """Serialize CLI updates; do not guess whether an abandoned writer is safe."""
    lock = path.with_suffix('.lock')
    try:
        stream = lock.open('x', encoding='utf-8')
    except FileExistsError as exc:
        raise ValueError(f'control update already locked: {lock}; retry or inspect the writer') from exc
    try:
        with stream:
            yield
    finally:
        lock.unlink(missing_ok=True)


def request_control(directory: Path, *, timeout: float | None = None, stop: bool = False,
                    drain: bool = False, reason: str | None = None) -> dict:
    """Update only the verified, locally owned current invocation. Never send PID signals."""
    from pbench.experiments.registry import _data_roots

    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError('job timeout must be positive and finite')
    if stop and drain:
        raise ValueError('choose immediate stop or drain, not both')
    if timeout is not None and (stop or drain):
        raise ValueError('cannot extend and stop in the same request')
    if reason is not None and (not isinstance(reason, str) or not reason.strip() or not (stop or drain)):
        raise ValueError('stop reason must be nonempty text accompanying stop or drain')
    owners = [(root / 'active.json', load_json(root / 'active.json'))
              for root in _data_roots(directory) if (root / 'active.json').exists()]
    if len(owners) != 1:
        raise ValueError('expected one active owner; batch is inactive or has ambiguous ownership')
    active_path, owner = owners[0]
    if owner.get('host') != socket.gethostname():
        raise ValueError('run this control command on the batch owner host')
    if not process_alive(owner):
        raise ValueError('batch owner has stopped; no control was sent')
    if not owner.get('invocation_id'):
        raise ValueError('owner does not support runtime controls; use its existing interrupt mechanism')
    path = control_path(directory, owner['invocation_id'])
    with _writer_lock(path):
        current = load_json(active_path)
        if _identity(current) != _identity(owner) or not process_alive(current):
            raise ValueError('batch ownership changed during control update')
        data = load_control(path)
        if _identity(data) != _identity(owner):
            raise ValueError('control belongs to a different invocation')
        old = data['job_timeout_seconds']
        if timeout is not None:
            if data.get('stop_requested') or data.get('drain_requested'):
                raise ValueError('batch is stopping; cannot extend')
            if timeout <= old:
                raise ValueError(f'extension must exceed current job timeout ({old:g}s)')
            data['job_timeout_seconds'] = timeout
        if stop:
            data['stop_requested'] = True
        if drain:
            if data.get('stop_requested'):
                raise ValueError('batch is already stopping immediately; cannot change to drain')
            data['drain_requested'] = True
        action = 'stop' if stop else 'drain' if drain else 'extend'
        if stop or drain:
            data['stop_reason'] = reason.strip() if reason is not None else 'user_requested'
            data['stop_requested_at'] = datetime.now(timezone.utc).isoformat()
        data['history'].append({'at': datetime.now(timezone.utc).isoformat(),
                                'action': action,
                                **({'reason': data['stop_reason']} if stop or drain else {}),
                                'old_job_timeout_seconds': old,
                                'new_job_timeout_seconds': data['job_timeout_seconds']})
        atomic_write_json(path, data)
    return owner


def stop_batch(directory: Path, *, wait_seconds: float = 60, reason: str | None = None) -> dict:
    if not math.isfinite(wait_seconds) or wait_seconds <= 0:
        raise ValueError('stop wait must be positive and finite')
    owner = request_control(directory, stop=True, reason=reason)
    from pbench.experiments.registry import _data_roots
    deadline = time.monotonic() + wait_seconds
    while True:
        records = [owner, *owner.get('workers', [])]
        for root in _data_roots(directory):
            path = root / 'active.json'
            if path.exists():
                try:
                    current = load_json(path)
                except FileNotFoundError:
                    continue  # Driver finished cleanup between exists() and read.
                if _identity(current) != _identity(owner):
                    raise ValueError('ownership changed while stopping; inspect the new invocation')
                records.extend(current.get('workers', []))
        if not any(process_alive(item) for item in records):
            from pbench.experiments.batch import scan_batch
            return scan_batch(directory)
        if time.monotonic() >= deadline:
            raise ValueError('stop requested but cleanup has not finished; inspect status (no force kill sent)')
        time.sleep(.2)


def budget_precheck(config: dict, timeout: float) -> dict:
    """Deterministic budget arithmetic, not a latency forecast or a paid probe."""
    run = config.get('run', {})
    cap = run.get('max_model_calls')
    interactions = run.get('max_interactions')
    opportunities = cap or interactions
    model = config.get('agent', {}).get('settings', {}).get('model', {})
    return {'game_time_seconds': run.get('time_limit_seconds'),
            'max_interactions': interactions, 'max_model_calls': cap,
            'count_agent_time': run.get('count_agent_time', False),
            'job_timeout_seconds': timeout,
            'wall_seconds_per_opportunity': timeout / opportunities if opportunities else None,
            'opportunity_basis': 'model_calls' if cap else 'interactions' if interactions else None,
            'model_wait': {key: model.get(key) for key in ('connect_timeout_seconds', 'timeout_seconds',
                            'total_timeout_seconds', 'retry_attempts', 'retry_backoff_seconds', 'refusal_retry')},
            'note': 'Not an ETA: execution and retries consume wall time too; interaction count may not bound API attempts.'}
