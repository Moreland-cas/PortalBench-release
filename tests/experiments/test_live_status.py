"""Live polling remains separate from scoring and tolerates absent telemetry."""
import json

import pytest

from pbench import live_status as live
from pbench.io import atomic_write_json, load_json
from pbench.harnesses.common.trace import emit_model_trace
from tests.support.batch import make_batch, make_attempt


def identity():
    return dict(batch_id='demo', invocation_id='test', run_id='run', map='map.yaml')


def snapshot(tmp_path):
    atomic_write_json(tmp_path / 'attempt.json', identity())
    atomic_write_json(tmp_path / 'record.json', {'state': 'finished'})
    clock = [1000.0]
    worker = live.WorkerStatus(tmp_path / 'live.json', identity(),
                               clock=lambda: clock[0], monotonic=lambda: clock[0])
    return worker, clock


def test_request_errors_budget_and_rolling_window(tmp_path):
    worker, clock = snapshot(tmp_path)
    worker.event({'type': 'model_request', 'request': {'secret': 'never save'}})
    worker.event({'type': 'model_error', 'status_code': 429, 'error_category': 'rate_limit',
                  'retry_delay_seconds': 8, 'response_complete': False})
    state = live.read_live(tmp_path, now=1000)
    assert state['phase'] == 'backoff'
    assert state['retry_until'] is not None
    assert state['completed_model_calls'] == 0
    assert state['recent_requests']['rate_limit_fraction'] == 1
    clock[0] += 9
    worker.event({'type': 'model_request'})
    worker.event({'type': 'model_error', 'status_code': 503, 'response_complete': False})
    worker.event({'type': 'model_request'})
    worker.event({'type': 'model_response'})
    worker.event({'type': 'model_error', 'response_complete': True, 'error_category': 'invalid_json'})
    state = live.read_live(tmp_path, now=1009)
    assert state['request_attempts'] == 3 and state['completed_model_calls'] == 1
    assert state['recent_requests']['finished_attempts'] == 3
    assert state['recent_requests']['counts'] == {'ok': 1, '429': 1, '5xx': 1, 'other': 0}
    assert 'never save' not in (tmp_path / 'live.json').read_text()
    state = live.read_live(tmp_path, now=1310)
    assert state['recent_requests']['finished_attempts'] == 0
    assert state['recent_requests']['http_5xx_fraction'] is None
    assert state['snapshot_age_seconds'] == 301


def test_transport_activity_is_throttled_and_observes_heartbeats(tmp_path):
    worker, clock = snapshot(tmp_path)
    token = live._current.set(worker)
    try:
        worker.update(force=True)
        original = load_json(worker.path)
        live.transport_activity()
        assert load_json(worker.path) == original
        clock[0] += 2
        live.transport_activity()
        assert load_json(worker.path)['last_data_at'] == live._stamp(1002)
    finally:
        live._current.reset(token)


def test_disabled_or_broken_telemetry_never_changes_model_trace(tmp_path, monkeypatch):
    worker, _ = snapshot(tmp_path)
    def broken(*args):
        raise OSError('disk unavailable')
    monkeypatch.setattr(live, 'atomic_write_json', broken)
    token = live._current.set(worker)
    try:
        emit_model_trace({'type': 'model_request'})
        assert worker.data['request_attempts'] == 1
    finally:
        live._current.reset(token)


def test_read_rejects_wrong_run_or_worker_and_tolerates_damage(tmp_path):
    worker, _ = snapshot(tmp_path)
    worker.update(force=True)
    assert live.read_live(tmp_path, now=1000)['alive'] is True
    atomic_write_json(tmp_path / 'record.json', {'state': 'running', 'pid': -1})
    assert live.read_live(tmp_path) is None
    atomic_write_json(tmp_path / 'record.json', {'state': 'finished'})
    atomic_write_json(tmp_path / 'attempt.json', {**identity(), 'run_id': 'new-run'})
    assert live.read_live(tmp_path) is None
    (tmp_path / 'live.json').write_text('{')
    assert live.read_live(tmp_path) is None


def test_live_cli_never_inspects_decision_logs(tmp_path, monkeypatch, capsys):
    from pbench.cli import experiments
    from pbench.experiments import batch
    directory, meta = make_batch(tmp_path)
    attempt, _ = make_attempt(directory, meta, 0)
    with live.worker_status(attempt / 'attempt.json'):
        live.update_live(phase='api_request', force=True, game_time_seconds=20,
                         interaction_count=3, completed_model_calls=2)
    def forbidden(*args, **kwargs):
        pytest.fail('live polling scanned the decision logs')
    monkeypatch.setattr(batch, 'scan_batch', forbidden)
    experiments._main(['status', 'demo', '--json', '--live', '--results-root', str(directory.parent)])
    state = json.loads(capsys.readouterr().out)[0]
    assert state['live_only']
    assert state['maps'][0]['live']['game_time_seconds'] == 20
    assert state['maps'][1]['live'] is None
    assert not (directory / 'status.json').exists()


def test_runner_stream_and_budget_hooks_work_together(tmp_path):
    from pbench.experiments.runner import ExpRunner
    from pbench.harnesses.base import HarnessResult
    from tests.support.experiment import AgentEnvironment, Clock, Runtime, make_config
    clock = Clock()
    atomic_write_json(tmp_path / 'attempt.json', identity())
    atomic_write_json(tmp_path / 'record.json', {'state': 'finished'})
    def agent(obs):
        emit_model_trace({'type': 'model_request'})
        emit_model_trace({'type': 'model_response', 'api_seconds': 1})
        return HarnessResult(actions=None)
    with live.worker_status(tmp_path / 'attempt.json'):
        run = ExpRunner(Runtime(), make_config(tmp_path), agent=agent, monotonic=clock,
            agent_env_factory=lambda runtime, config, executor: AgentEnvironment(runtime, config, executor, clock))
        try:
            run.start()
            run.infer_action()
            run.execute_pending_action()
            run.stop()
            state = live.read_live(tmp_path)
            assert state['interaction_count'] == 1
            assert state['completed_model_calls'] == 1
            assert state['game_time_seconds'] is not None
            assert state['max_interactions'] == run.config.run.max_interactions
        finally:
            run.stop()


def test_real_stream_reports_transport_activity_without_persisting_text(tmp_path, monkeypatch):
    from tests.baselines.test_model_stream import invoke, sse, event
    worker, _ = snapshot(tmp_path)
    token = live._current.set(worker)
    try:
        response, _, _ = invoke(monkeypatch, [(200, sse(event('{"ok":true}', finish='stop')))])
        assert response == {'ok': True}
        state = live.read_live(tmp_path, now=1000)
        assert state['last_data_at'] is not None
        assert state['last_response_at'] is not None
        assert state['completed_model_calls'] == 1
        assert 'raw_text' not in (tmp_path / 'live.json').read_text()
    finally:
        live._current.reset(token)


def test_normal_status_includes_live_without_changing_validity(tmp_path):
    from pbench.experiments.batch import scan_batch
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    with live.worker_status(attempt / 'attempt.json'):
        live.update_live(phase='finished', force=True, terminal_status='time_limit')
    state = scan_batch(directory, meta)
    assert state['counts']['valid'] == 1
    assert state['maps'][0]['live']['phase'] == 'finished'
    assert state['maps'][0]['attempts'][0]['live']['terminal_status'] == 'time_limit'


def test_worker_exit_persists_terminal_state_and_dead_process_is_explicit(tmp_path, monkeypatch):
    import queue
    import threading
    from types import SimpleNamespace
    from pbench.experiments import scheduler, runtime_control
    atomic_write_json(tmp_path / 'attempt.json', identity())
    atomic_write_json(tmp_path / 'record.json', {'state': 'finished'})
    monkeypatch.setattr(scheduler.os, 'setsid', lambda: None, raising=False)
    monkeypatch.setattr(scheduler, '_run_job', lambda job: {'status': 'model_service_error'})
    result = queue.Queue()
    ready = threading.Event()
    scheduler._run_job_entrypoint(SimpleNamespace(config_path=tmp_path / 'attempt.json'), result, ready)
    assert ready.is_set() and result.get()['status'] == 'model_service_error'
    monkeypatch.setattr(runtime_control, 'process_alive', lambda data: False)
    state = live.read_live(tmp_path)
    assert state['phase'] == 'finished'
    assert state['terminal_status'] == 'model_service_error'
    assert state['alive'] is False
