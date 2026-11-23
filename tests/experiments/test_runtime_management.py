"""Operational controls preserve scientific conditions and explicit result coverage."""
import json
import os
import queue
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

from pbench.cli import experiments as cli
from pbench.experiments import batch, results, runtime_control as controls, scheduler
from pbench.experiments.registry import data_dir_for
from pbench.io import atomic_write_json, load_json
from tests.support.batch import make_batch, make_attempt


def owner_record():
    return {'host': socket.gethostname(), 'pid': os.getpid(),
            'process_started': psutil.Process().create_time(), 'invocation_id': 'test-invocation', 'workers': []}


def live_control(directory, timeout=10):
    owner = owner_record()
    data = data_dir_for(directory)
    data.mkdir(parents=True, exist_ok=True)
    control = controls.RuntimeControl(directory, owner, timeout)
    atomic_write_json(data / 'active.json', owner)
    return control, owner


def test_partial_report_uses_valid_subset_and_keeps_formal_results(tmp_path):
    directory, meta = make_batch(tmp_path, 2)
    make_attempt(directory, meta, 0)
    frozen = (directory / 'experiment.json').read_bytes()
    with pytest.raises(ValueError, match='incomplete'):
        results.evaluate_batch(directory)
    partial = results.evaluate_batch(directory, allow_partial=True)
    assert partial['partial'] and not partial['complete']
    assert partial['n_runs'] == 1
    assert partial['coverage']['planned'] == 2
    assert partial['coverage']['valid'] == 1
    assert partial['coverage']['missing'][0]['map'] == 'map_1.yaml'
    assert partial['summary']['progress']['curve']['complete']
    assert partial['summary']['integrity']['planned_map_runs'] == 1  # Explicit subset scope.
    assert not (directory / 'results.json').exists()
    assert 'PARTIAL SNAPSHOT' in (directory / 'partial-report.html').read_text(encoding='utf-8')
    assert len(list((directory / 'partial-reports').glob('*.html'))) == 1
    make_attempt(directory, meta, 1)
    results.evaluate_batch(directory)
    files = [directory / 'results.json', directory / 'report.html', *list((directory / 'reports').glob('*.html'))]
    saved = {p: p.read_bytes() for p in files}
    results.evaluate_batch(directory, allow_partial=True)
    assert all(p.read_bytes() == content for p, content in saved.items())
    assert (directory / 'experiment.json').read_bytes() == frozen


def test_empty_partial_snapshot_has_coverage_without_fabricated_score(tmp_path):
    directory, _ = make_batch(tmp_path)
    payload = results.evaluate_batch(directory, allow_partial=True)
    assert payload['n_runs'] == 0
    assert payload['summary']['task']['success_rate'] is None
    assert payload['coverage']['valid'] == 0
    assert (directory / 'partial-report.html').exists()


def test_status_separates_maps_attempts_usage_and_dead_workers(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    make_attempt(directory, meta, 0, 1, stop='agent_error')
    make_attempt(directory, meta, 0, 2)
    data = data_dir_for(directory)
    owner = owner_record()
    owner['process_started'] -= 100  # Reused PID, not a live owner.
    owner['workers'] = [{'pid': os.getpid(), 'process_started': owner['process_started']}]
    atomic_write_json(data / 'active.json', owner)
    state = batch.scan_batch(directory)
    assert sum(state['counts'].values()) == 1
    assert state['counts']['valid'] == 1
    assert state['attempt_usage']['selected']['attempts'] == 1
    assert state['attempt_usage']['nonselected']['attempts'] == 1
    assert state['processes'][0]['alive'] is False
    assert state['processes'][0]['workers'][0]['alive'] is False
    assert state['lifecycle'] == 'complete'


def test_extend_is_invocation_scoped_monotone_and_does_not_change_frozen_files(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    control, owner = live_control(directory)
    frozen = (directory / 'experiment.json').read_bytes()
    cli.main(['extend', 'demo', '--job-timeout', '20', '--results-root', str(directory.parent)])
    assert control.job_timeout() == 20
    data = load_json(control.path)
    assert data['history'][0]['old_job_timeout_seconds'] == 10
    assert data['history'][0]['new_job_timeout_seconds'] == 20
    with pytest.raises(ValueError, match='exceed'):
        controls.request_control(directory, timeout=10)
    data['invocation_id'] = 'stale'
    data['job_timeout_seconds'] = 999
    data['stop_requested'] = True
    atomic_write_json(control.path, data)
    assert control.job_timeout() == 20 and not control.stop_requested()
    with pytest.raises(ValueError, match='different invocation'):
        controls.request_control(directory, timeout=30)
    assert (directory / 'experiment.json').read_bytes() == frozen


@pytest.mark.parametrize('value', [0, -1, float('nan'), float('inf')])
def test_invalid_extension_is_rejected(tmp_path, value):
    with pytest.raises(ValueError, match='positive and finite'):
        controls.request_control(tmp_path, timeout=value)


@pytest.mark.parametrize('kind', ['remote', 'reused_pid'])
def test_controls_refuse_remote_or_reused_owner(tmp_path, kind):
    directory, _ = make_batch(tmp_path, 1)
    control, owner = live_control(directory)
    if kind == 'remote':
        owner['host'] += '-remote'
    else:
        owner['process_started'] -= 100
    atomic_write_json(data_dir_for(directory) / 'active.json', owner)
    with pytest.raises(ValueError, match='owner host|owner has stopped'):
        controls.request_control(directory, stop=True)
    assert not control.stop_requested()


def test_control_file_damage_does_not_shorten_or_stop(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    control.path.write_text('{broken')
    assert control.job_timeout() == 10
    assert not control.stop_requested()


def test_stop_is_sticky_and_rejects_extension(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    controls.request_control(directory, stop=True)
    assert control.stop_requested()
    with pytest.raises(ValueError, match='stopping'):
        controls.request_control(directory, timeout=20)


def test_stop_timeout_never_claims_cleanup(tmp_path, monkeypatch):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    ticks = iter([0., 1.])
    monkeypatch.setattr(controls.time, 'monotonic', lambda: next(ticks))
    with pytest.raises(ValueError, match='cleanup has not finished'):
        controls.stop_batch(directory, wait_seconds=.1)
    assert control.stop_requested()


def test_cli_stop_stays_successful_when_report_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(controls, 'stop_batch', lambda *a, **kw: {'complete': False, 'counts': {'valid': 1}})
    monkeypatch.setattr(cli, 'evaluate_batch', lambda *a, **kw: (_ for _ in ()).throw(OSError('disk full')))
    cli.main(['stop', 'demo', '--results-root', str(tmp_path)])
    output = capsys.readouterr().out
    assert 'owner and workers exited' in output and 'disk full' in output


def test_watchdog_extension_takes_effect_from_original_start(tmp_path, monkeypatch):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory, timeout=1)
    controls.request_control(directory, timeout=20)
    class ResultQueue:
        def get(self, timeout):
            assert timeout == 5  # 20 - (102 - 100), not the expired old deadline.
            return {'status': 'completed'}
    monkeypatch.setattr(scheduler.time, 'monotonic', lambda: 102.)
    job = SimpleNamespace(map_name='map', config_path='map.yaml')
    assert scheduler._drain_result(None, ResultQueue(), 0, job,
            runtime_control=control, started_monotonic=100.)['status'] == 'completed'


def test_watchdog_stop_returns_interrupted_without_waiting(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    controls.request_control(directory, stop=True)
    job = scheduler.SuiteJob(config_path='map.yaml', map_name='map', rank=0,
                            xvfb_display_id=100, portal_netconport=12000, vnc_server_port=13000)
    entry = scheduler._drain_result(None, queue.Queue(), 10, job,
                                    runtime_control=control, started_monotonic=0.)
    assert entry['status'] == 'interrupted'


def test_budget_precheck_is_arithmetic_not_a_latency_forecast():
    info = controls.budget_precheck({'run': {'time_limit_seconds': 300, 'max_interactions': 300,
                                            'count_agent_time': False}}, 3600)
    assert info['wall_seconds_per_opportunity'] == 12
    assert info['count_agent_time'] is False
    assert info['opportunity_basis'] == 'interactions'
    assert 'Not an ETA' in info['note']


def test_stop_waits_for_real_owner_and_worker_exit_then_writes_snapshot(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    script = '''
import pathlib,subprocess,sys,time,psutil
from pbench.experiments.runtime_control import RuntimeControl
from pbench.experiments.registry import data_dir_for
from pbench.io import atomic_write_json
import socket,os
directory=pathlib.Path(sys.argv[1]); data=data_dir_for(directory); data.mkdir(parents=True,exist_ok=True)
worker=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
owner={'host':socket.gethostname(),'pid':os.getpid(),'process_started':psutil.Process().create_time(),
       'invocation_id':'real-stop','workers':[{'pid':worker.pid,'process_started':psutil.Process(worker.pid).create_time()}]}
try:
 control=RuntimeControl(directory,owner,60)
 atomic_write_json(data/'active.json',owner)
 while not control.stop_requested():time.sleep(.02)
finally:
 worker.terminate();worker.wait(timeout=5)
 (data/'active.json').unlink(missing_ok=True)
'''
    driver = subprocess.Popen([sys.executable, '-c', script, str(directory)])
    active = data_dir_for(directory) / 'active.json'
    owner = None
    try:
        deadline = time.monotonic() + 15
        while not active.exists():
            assert driver.poll() is None
            assert time.monotonic() < deadline
            time.sleep(.02)
        owner = load_json(active)
        cli.main(['stop', 'demo', '--wait', '15', '--results-root', str(directory.parent)])
        driver.wait(timeout=5)
        assert not controls.process_alive(owner)
        assert not any(controls.process_alive(w) for w in owner['workers'])
        payload = load_json(directory / 'partial-results.json')
        assert payload['coverage']['lifecycle'] == 'stopped'
        assert payload['coverage']['valid'] == 0
    finally:
        if driver.poll() is None:
            driver.terminate()
            driver.wait(timeout=5)
        if owner:
            for worker in owner['workers']:
                if controls.process_alive(worker):
                    psutil.Process(worker['pid']).kill()


def test_status_preserves_reported_subtotals_when_failed_usage_is_unknown(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0, stop='agent_error')
    records = [json.loads(line) for line in (attempt / 'decisions.jsonl').read_text().splitlines()]
    records.insert(1, {'type': 'model_response', 'run_id': records[0]['run_id'],
        'call_id': 'one', 'response_complete': True, 'usage': {
            'prompt_tokens': 100, 'completion_tokens': 10, 'cost': .01}})
    records.insert(2, {'type': 'model_error', 'run_id': records[0]['run_id'],
        'error_category': 'provider_refusal', 'response_complete': False})
    (attempt / 'decisions.jsonl').write_text('\n'.join(json.dumps(row) for row in records))
    state = batch.scan_batch(directory)
    usage = state['attempt_usage']['nonselected']
    assert usage['reported_cost_usd'] == .01
    assert usage['cost_usd_total'] is None
    assert usage['failed_attempts_with_unknown_usage'] == 1
    assert state['maps'][0]['attempts'][0]['model_errors'] == {'provider_refusal': 1}


def test_damaged_control_is_diagnostic_not_a_broken_status_command(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    path = controls.control_path(directory, 'broken')
    path.parent.mkdir()
    path.write_text('{bad')
    state = batch.scan_batch(directory)
    assert state['control_warnings']
    assert state['counts']['pending'] == 1


@pytest.mark.parametrize('field,value', [
    ('job_timeout_seconds', 'ten'), ('job_timeout_seconds', float('nan')),
    ('job_timeout_seconds', True), ('stop_requested', 'false'),
    ('history', {}), ('started_at', 10), ('started_at', 'not-a-timestamp'),
    ('started_at', '2026-10-23T00:00:00'),
])
def test_malformed_control_is_ignored_by_driver_and_rejected_by_cli(tmp_path, field, value):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    data = load_json(control.path)
    data[field] = value
    atomic_write_json(control.path, data)
    assert control.job_timeout() == 10
    assert not control.stop_requested()
    with pytest.raises(ValueError, match='control'):
        controls.request_control(directory, timeout=20)
    state = batch.scan_batch(directory)
    assert state['lifecycle'] == 'running'
    assert state['control_warnings']


def test_status_does_not_apply_a_historical_stop_to_new_preflight_owner(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, owner = live_control(directory)
    controls.request_control(directory, stop=True)
    assert batch.scan_batch(directory)['lifecycle'] == 'stopping'
    owner.pop('invocation_id')  # Resume is in preflight, no new control yet.
    atomic_write_json(data_dir_for(directory) / 'active.json', owner)
    state = batch.scan_batch(directory)
    assert state['lifecycle'] == 'running'
    assert state['runtime_control'] is None


def test_status_exposes_current_effective_timeout_and_audit_history(tmp_path):
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    controls.request_control(directory, timeout=20)
    state = batch.scan_batch(directory)
    assert state['runtime_control']['job_timeout_seconds'] == 20
    assert state['runtime_control']['history'][0]['action'] == 'extend'


@pytest.mark.parametrize('stop_before_dispatch', [False, True])
def test_runtime_stop_halts_scheduler_dispatch_and_retains_finished_entries(tmp_path, monkeypatch,
                                                                          stop_before_dispatch):
    from tests.experiments.test_scheduler import TestDynamicSuite
    fixture = TestDynamicSuite()
    fixture._install(monkeypatch, 1, ['time_limit'])
    directory, _ = make_batch(tmp_path, 1)
    control, _ = live_control(directory)
    dispatched = []
    if stop_before_dispatch:
        controls.request_control(directory, stop=True)

    def drain(proc, q, timeout, job, *, runtime_control, started_monotonic):
        assert runtime_control is control
        assert started_monotonic <= time.monotonic()
        dispatched.append(job.map_name)
        controls.request_control(directory, stop=True)
        return {'map': job.map_name, 'config': job.config_path,
                'status': 'time_limit', 'run_end_present': True}

    monkeypatch.setattr(scheduler, '_drain_result', drain)
    timing = scheduler.TimingLog.create(tmp_path / 'timing.json', suite='s', arm='parallel', workers=1)
    entries, aborted, interrupted = scheduler.run_dynamic_suite(
        [tmp_path / f'{i}.yaml' for i in range(3)], ['a.yaml', 'b.yaml', 'c.yaml'],
        workers=1, job_timeout_s=10, game_folder=None, output_dir=tmp_path,
        timing=timing, display_base=100, console_port_base=12000, vnc_port_base=13000,
        runtime_control=control)
    assert interrupted
    assert dispatched == ([] if stop_before_dispatch else ['a.yaml'])
    assert [entry['map'] for entry in entries] == dispatched
