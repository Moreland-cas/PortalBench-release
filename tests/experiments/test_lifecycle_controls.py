"""Operational draining and cancellation must preserve scientific artifacts."""
from copy import deepcopy
from pathlib import Path
import queue
import threading

import pytest

from pbench import live_status as live
from pbench.cli import experiments as cli
from pbench.experiments import batch, runtime_control as controls, scheduler
from pbench.io import atomic_write_json, load_json
from tests.experiments.test_runtime_management import live_control
from tests.experiments.test_scheduler import TestDynamicSuite as _Suite
from tests.experiments.test_live_status import snapshot
from tests.support.batch import make_batch, make_attempt


def test_drain_is_sticky_can_escalate_and_keeps_scientific_config(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    frozen = (directory / 'experiment.json').read_bytes()
    control, _ = live_control(directory)
    controls.request_control(directory, drain=True, reason='merge experiments')
    assert control.drain_requested() and not control.stop_requested()
    assert batch.scan_batch(directory)['lifecycle'] == 'draining'
    with pytest.raises(ValueError, match='stopping'):
        controls.request_control(directory, timeout=20)
    # A stale rewrite cannot reopen a scheduler that has observed the request.
    data = load_json(control.path)
    data['drain_requested'] = False
    atomic_write_json(control.path, data)
    assert control.drain_requested()
    controls.request_control(directory, stop=True, reason='stop now')
    assert control.stop_requested()
    assert load_json(control.path)['stop_reason'] == 'stop now'
    with pytest.raises(ValueError, match='already stopping'):
        controls.request_control(directory, drain=True)
    assert (directory / 'experiment.json').read_bytes() == frozen


def test_old_control_and_invocation_identity_still_checked(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    data = load_json(control.path)
    data.pop('drain_requested')
    data.pop('stop_reason')
    atomic_write_json(control.path, data)
    assert not control.drain_requested()
    assert controls.load_control(control.path)['stop_requested'] is False
    data['invocation_id'] = 'other'
    data['drain_requested'] = True
    atomic_write_json(control.path, data)
    assert not control.drain_requested()
    with pytest.raises(ValueError, match='different invocation'):
        controls.request_control(directory, drain=True)


@pytest.mark.parametrize('kwargs', [dict(stop=True, drain=True), dict(drain=True, timeout=20),
    dict(drain=True, reason=' '), dict(reason='alone')])
def test_invalid_control_requests_do_not_write(tmp_path, kwargs):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    original = control.path.read_bytes()
    with pytest.raises(ValueError):
        controls.request_control(directory, **kwargs)
    assert control.path.read_bytes() == original


def test_cli_drain_returns_without_waiting_or_evaluating(tmp_path, monkeypatch):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    monkeypatch.setattr(controls, 'stop_batch', lambda *a, **k: pytest.fail('drain waited'))
    monkeypatch.setattr(cli, 'evaluate_batch', lambda *a, **k: pytest.fail('drain evaluated'))
    cli.main(['stop', 'demo', '--after-current', '--reason', 'merge',
              '--results-root', str(directory.parent)])
    assert control.drain_requested() and not control.stop_requested()
    assert load_json(control.path)['stop_reason'] == 'merge'


@pytest.mark.parametrize('already_draining', [False, True])
def test_scheduler_drain_finishes_active_workers_without_refill(tmp_path, monkeypatch, already_draining):
    _Suite()._install(monkeypatch, 2, [])
    draining = threading.Event()
    barrier = threading.Barrier(2)
    finished = []
    class Control:
        stop_requested = staticmethod(lambda: False)
        drain_requested = staticmethod(draining.is_set)
    def complete(proc, result_queue, timeout, job, **kwargs):
        barrier.wait(timeout=5)  # Both workers must have launched before drain.
        draining.set()
        return {'config': job.config_path, 'status': 'time_limit', 'run_end_present': True}
    monkeypatch.setattr(scheduler, '_drain_result', complete)
    if already_draining:
        draining.set()
    timing = scheduler.TimingLog.create(tmp_path / 'timing.json', suite='s', arm='parallel', workers=2)
    timing.payload['invocations'] = [{'id': 'test'}]
    entries, aborted, interrupted = scheduler.run_dynamic_suite(
        [tmp_path / f'{i}.yaml' for i in range(4)], [f'{i}.yaml' for i in range(4)],
        workers=2, job_timeout_s=60, game_folder='/game', output_dir=tmp_path, timing=timing,
        display_base=200, console_port_base=22000, vnc_port_base=23000,
        runtime_control=Control(), on_job_finish=lambda entry: finished.append(deepcopy(entry)))
    assert not aborted and interrupted
    assert len(entries) == (0 if already_draining else 2)
    assert {e['map'] for e in entries} == (set() if already_draining else {'0.yaml', '1.yaml'})
    assert sorted(finished, key=lambda e: e['map']) == sorted(entries, key=lambda e: e['map'])
    assert all(e['status'] == 'time_limit' and e['invocation'] == 0 for e in entries)


def test_queued_completed_result_survives_immediate_stop():
    result_queue = queue.Queue()
    entry = {'status': 'time_limit', 'run_end_present': True}
    result_queue.put(entry)
    class Control:
        stop_requested = staticmethod(lambda: True)
    assert scheduler._drain_result(None, result_queue, 10, None,
                                   runtime_control=Control(), started_monotonic=0) == entry


def test_attempt_is_finalized_once_without_touching_trace_or_selection(tmp_path):
    directory, meta = make_batch(tmp_path, 2)
    previous, _ = make_attempt(directory, meta, 0)
    batch.scan_batch(directory)
    originals = {p: p.read_bytes() for p in previous.rglob('*') if p.is_file()}
    selection = load_json(directory / 'status.json')['selection']
    attempt, run = make_attempt(directory, meta, 1)
    raw = {p: p.read_bytes() for p in attempt.iterdir() if p.is_file() and p.name != 'record.json'}
    entry = {'map': meta['maps'][1]['map'], 'status': 'time_limit', 'run_dir': str(run)}
    batch._finish_attempt(attempt, entry)
    original_hash = (attempt / 'record.json').read_bytes()
    batch._finish_attempt(attempt, entry)
    assert (attempt / 'record.json').read_bytes() == original_hash
    assert all(p.read_bytes() == value for p, value in raw.items())
    state = batch.scan_batch(directory)
    assert state['counts']['valid'] == 2
    assert state['selection'][meta['maps'][0]['map']] == selection[meta['maps'][0]['map']]
    assert all(p.read_bytes() == value for p, value in originals.items())
    with pytest.raises(ValueError, match='cannot change finalized'):
        batch._finish_attempt(attempt, {**entry, 'status': 'interrupted'})


@pytest.mark.parametrize('phase,unknown', [('api_request', True), ('backoff', False), (None, None)])
def test_user_cancellation_records_unknown_usage_without_fabricating_run_end(tmp_path, phase, unknown):
    directory, meta = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    controls.request_control(directory, stop=True, reason='merge')
    attempt, _ = make_attempt(directory, meta, 0)
    decisions = attempt / 'decisions.jsonl'
    decisions.write_text(decisions.read_text().splitlines()[0] + '\n', encoding='utf-8')
    before = decisions.read_bytes()
    if phase:
        with live.worker_status(attempt / 'attempt.json'):
            live.model_event({'type': 'model_request'})
            if phase == 'backoff':
                live.model_event({'type': 'model_error', 'response_complete': False, 'retry_delay_seconds': 1})
    batch._finish_attempt(attempt, {'status': 'interrupted', 'map': meta['maps'][0]['map']}, control=control)
    termination = load_json(attempt / 'record.json')['termination']
    assert termination['reason'] == 'merge'
    assert termination['request_usage_unknown'] is unknown
    assert decisions.read_bytes() == before
    state = batch.scan_batch(directory)
    assert state['counts']['valid'] == 0
    assert not state['selection']


def test_status_labels_stale_dead_and_remote_snapshots(tmp_path, monkeypatch):
    worker, _ = snapshot(tmp_path)
    worker.event({'type': 'model_request'})
    assert live.read_live(tmp_path, now=1000)['snapshot_state'] == 'live'
    state = live.read_live(tmp_path, now=1020)
    assert state['snapshot_state'] == 'stale' and state['phase'] == 'api_request'
    monkeypatch.setattr(controls, 'process_alive', lambda record: False)
    assert live.read_live(tmp_path, now=1020)['snapshot_state'] == 'exited'
    data = load_json(worker.path)
    data['host'] += '-remote'
    atomic_write_json(worker.path, data)
    assert live.read_live(tmp_path, now=1020)['snapshot_state'] == 'remote_unverified'


def test_status_exposes_current_identity_and_counts(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    _, owner = live_control(directory)
    state = batch.scan_batch(directory)
    assert state['observed_at']
    assert state['processes'][0]['process_started'] == owner['process_started']
    assert state['active_owner_count'] == 1 and state['live_worker_count'] == 0


def test_preflight_drain_creates_no_attempts(tmp_path, monkeypatch):
    from pbench.cli.run_suite import parse_args
    directory, meta = make_batch(tmp_path, 1)
    maps = [Path(item['map_path']) for item in meta['maps']]
    frozen = (directory / 'experiment.json').read_bytes()
    monkeypatch.setattr(batch, 'verify_resume', lambda *a, **k: (meta['config'], maps))
    def preflight(*a, **kwargs):
        controls.request_control(directory, drain=True, reason='merge')
        return []
    monkeypatch.setattr(scheduler, 'preflight', preflight)
    monkeypatch.setattr(scheduler, 'run_dynamic_suite', lambda *a, **k: pytest.fail('drain dispatched'))
    args = parse_args(['demo', '--results-root', str(directory.parent),
                       '--runtime-config', str(tmp_path / 'runtime.yaml')], resume=True)
    assert batch.run_batch(args, resume=True, supplied=['resume', 'demo']) == 130
    assert not list(directory.rglob('attempt.json'))
    assert (directory / 'experiment.json').read_bytes() == frozen
