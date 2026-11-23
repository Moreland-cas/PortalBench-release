"""Best-effort worker telemetry, independent of benchmark logs and budgets."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import time

import psutil

from pbench.io import atomic_write_json, load_json

_current = ContextVar('pbench_live_status', default=None)
WINDOW_SECONDS = 300
STALE_SECONDS = 10


def _stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


class WorkerStatus:
    def __init__(self, path, identity, *, clock=time.time, monotonic=time.monotonic):
        self.path, self.clock, self.monotonic = Path(path), clock, monotonic
        self.outcomes = deque()
        self.last_write = float('-inf')
        self.data = {**identity, 'version': 1, 'host': socket.gethostname(),
                     'pid': os.getpid(), 'process_started': psutil.Process().create_time(),
                     'phase': 'starting_game', 'phase_started_at': _stamp(clock()),
                     'game_time_seconds': None, 'interaction_count': 0,
                     'completed_model_calls': 0, 'request_attempts': 0,
                     'request_in_flight': False,
                     'last_data_at': None, 'last_response_at': None,
                     'last_request_at': None, 'retry_until': None}

    def update(self, *, phase=None, force=False, **values):
        now = self.clock()
        if phase is not None and phase != self.data['phase']:
            self.data.update(phase=phase, phase_started_at=_stamp(now))
            force = True
        if 'game_time_seconds' in values:
            values['budget_updated_at'] = _stamp(now)
        self.data.update(values)
        if not force and self.monotonic() - self.last_write < 1:
            return
        while self.outcomes and self.outcomes[0][0] < now - WINDOW_SECONDS:
            self.outcomes.popleft()
        payload = {**self.data, 'updated_at': _stamp(now),
                   '_request_outcomes': list(self.outcomes)}
        try:
            atomic_write_json(self.path, payload)
            self.last_write = self.monotonic()
        except OSError:
            pass  # Observability must never stop or change an experiment.

    def event(self, event):
        kind, now = event.get('type'), self.clock()
        if kind == 'model_request':
            self.update(phase='api_request', force=True, last_request_at=_stamp(now),
                        request_attempts=self.data['request_attempts'] + 1,
                        request_in_flight=True,
                        retry_until=None)
        elif kind == 'model_response':
            self.outcomes.append((now, 'ok'))
            self.update(phase='processing_response', force=True,
                        request_in_flight=False,
                        last_response_at=_stamp(now),
                        completed_model_calls=self.data['completed_model_calls'] + 1)
        elif kind == 'model_error' and event.get('response_complete') is not True:
            status = event.get('status_code')
            category = event.get('error_category')
            outcome = ('429' if status == 429 or category == 'rate_limit' else
                       '5xx' if isinstance(status, int) and 500 <= status < 600 else 'other')
            self.outcomes.append((now, outcome))
            delay = event.get('retry_delay_seconds')
            self.update(phase='backoff' if delay is not None else 'request_failed', force=True,
                        request_in_flight=False,
                        last_error_category=category,
                        retry_until=_stamp(now + delay) if delay is not None else None)


def update_live(**values):
    worker = _current.get()
    if worker is not None:
        worker.update(**values)


def model_event(event):
    worker = _current.get()
    if worker is not None:
        worker.event(event)


def transport_activity():
    worker = _current.get()
    if worker is not None:
        worker.update(last_data_at=_stamp(worker.clock()))


@contextmanager
def worker_status(config_path):
    """Only composed attempts have an owned directory for telemetry."""
    path = Path(config_path)
    worker = None
    if path.name == 'attempt.json':
        try:
            meta = load_json(path)
            identity = {key: meta[key] for key in ('batch_id', 'invocation_id', 'run_id', 'map')}
            worker = WorkerStatus(path.parent / 'live.json', identity)
        except (OSError, ValueError, KeyError, psutil.Error):
            pass
    token = _current.set(worker)
    try:
        if worker is not None:
            worker.update(force=True)
        yield
    finally:
        _current.reset(token)


def read_live(attempt, *, now=None):
    """Read numeric telemetry only; reject another attempt/process's snapshot."""
    try:
        meta = load_json(Path(attempt) / 'attempt.json')
        data = load_json(Path(attempt) / 'live.json')
        if data.get('version') != 1 or any(data.get(k) != meta.get(k) for k in
                ('batch_id', 'invocation_id', 'run_id', 'map')):
            return None
        record = load_json(Path(attempt) / 'record.json')
        if record.get('state') == 'running' and any(data.get(k) != record.get(k)
                for k in ('pid', 'process_started', 'host')):
            return None
        epoch = time.time() if now is None else now
        updated = datetime.fromisoformat(data['updated_at']).timestamp()
        outcomes = [(at, kind) for at, kind in data.pop('_request_outcomes', [])
                    if epoch - WINDOW_SECONDS <= at <= epoch]
        total = len(outcomes)
        counts = {kind: sum(value == kind for _, value in outcomes) for kind in ('ok', '429', '5xx', 'other')}
        data['recent_requests'] = {'window_seconds': WINDOW_SECONDS, 'finished_attempts': total,
            'counts': counts, 'rate_limit_fraction': counts['429'] / total if total else None,
            'http_5xx_fraction': counts['5xx'] / total if total else None}
        from pbench.experiments.runtime_control import process_alive
        data['alive'] = None if data['host'] != socket.gethostname() else process_alive(data)
        data['snapshot_age_seconds'] = max(0, epoch - updated)
        data['phase_age_seconds'] = max(0, epoch - datetime.fromisoformat(data['phase_started_at']).timestamp())
        data['observed_at'] = _stamp(epoch)
        data['snapshot_state'] = ('exited' if data['alive'] is False else
                                  'remote_unverified' if data['alive'] is None else
                                  'stale' if data['snapshot_age_seconds'] > STALE_SECONDS else 'live')
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def live_batch(directory, meta):
    """Fast polling: no decision traces, manifests, evaluation or status writes."""
    from pbench.experiments.registry import _data_roots
    rows = []
    roots = _data_roots(directory)
    for item in meta['maps']:
        attempts = sorted({p for root in roots for p in
            (root / 'maps' / Path(item['map']).stem).glob('attempt-*')}, key=lambda p: (p.name, str(p)))
        latest = attempts[-1] if attempts else None
        rows.append({'map': item['map'], 'attempt': latest.name if latest else None,
                     'live': read_live(latest) if latest else None})
    return {'id': meta['id'], 'live_only': True, 'maps': rows}
