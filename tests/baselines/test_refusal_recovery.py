"""Same-request refusal recovery through the real SDK, without network access."""
from collections import deque
import json

import httpx
import openai
import pytest

from pbench.harnesses.common import model_client
from pbench.harnesses.common.model_recovery import (
    ProviderRefusalError, RefusalRetryBudget, resolve_refusal_retry_policy,
)
from pbench.harnesses.common.model_stream import transport_hooks, generation_deadline
from pbench.harnesses.common.trace import record_model_calls
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from tests.baselines.test_agent_protocol import observation
from tests.baselines.test_model_stream import event, sse


ACTION = json.dumps({'observation': '', 'reasoning': '',
                     'actions': [{'name': 'turn', 'arguments': {'direction': 'left', 'degrees': 1}}]})


def refusal(*, body=None, partial=ACTION):
    return (200, sse(event(partial), {'error': body or {'code': 403, 'message': 'SAFETY'}}))


@pytest.fixture
def endpoint(monkeypatch):
    responses, requests, waits = deque(), [], []

    def handle(request):
        requests.append(json.loads(request.content))
        status, body = responses.popleft()
        return httpx.Response(status, stream=httpx.ByteStream(body), headers={
            'content-type': 'text/event-stream' if status == 200 else 'application/json'})

    with openai.OpenAI(api_key='sk-unit-secret', base_url='https://test/v1', max_retries=0,
                       http_client=httpx.Client(transport=httpx.MockTransport(handle),
                                                event_hooks=transport_hooks(1800))) as client:
        monkeypatch.setattr(model_client, '_shared_client', lambda *a: client)
        monkeypatch.setattr(model_client.time, 'sleep', waits.append)
        monkeypatch.setattr(model_client.random, 'uniform', lambda *a: 0)
        yield responses, requests, waits


def call(records, **kwargs):
    with record_model_calls(records.append):
        return model_client.call_llm('test', 'system', 'user', api_key='sk-unit-secret', **kwargs)


def test_midstream_refusal_retries_identical_payload_and_never_returns_partial_action(endpoint):
    responses, requests, waits = endpoint
    responses.extend([refusal(), (200, sse(event('{}', finish='stop')))])
    records = []
    assert call(records, user_images=['data:image/jpeg;base64,current']) == {}
    assert requests[0] == requests[1]
    assert waits == [15]
    error = next(r for r in records if r['type'] == 'model_error')
    assert error['error_category'] == 'provider_refusal'
    assert error['recovery'] == 'retry'
    assert error['diagnostics']['partial_text'] == ACTION
    assert error['diagnostics']['response_id'] == 'test-id'
    assert error['diagnostics']['body']['code'] == 403
    assert [r['type'] for r in records].count('model_response') == 1
    assert 'request_fingerprint' not in error and 'request_fingerprint' not in records[-1]
    assert records[-1]['run_refusal_retries_used'] == 1


def test_repeated_refusal_stops_after_two_extra_attempts(endpoint):
    responses, requests, waits = endpoint
    responses.extend([refusal()] * 3)
    records = []
    with pytest.raises(ProviderRefusalError, match='decision_retry_limit'):
        call(records)
    assert len(requests) == 3 and waits == [15, 45]
    assert records[-1]['recovery'] == 'stop_run'
    assert records[-1]['refusal_stop_reason'] == 'decision_retry_limit'
    assert not any(r['type'] == 'model_response' for r in records)


def test_run_quota_is_shared_between_decisions_but_not_agents(endpoint):
    responses, requests, waits = endpoint
    agent = NativeAgent(api_key='sk-unit-secret')
    for _ in range(4):
        responses.extend([refusal(), (200, sse(event(ACTION, finish='stop')))])
        assert agent(observation()) is not None
    assert agent.refusal_retry_budget.used == 4
    responses.append(refusal())
    with pytest.raises(ProviderRefusalError, match='run_retry_limit'):
        agent(observation())
    assert len(requests) == 9 and len(waits) == 4
    fresh = NativeAgent(api_key='sk-unit-secret')
    assert fresh.refusal_retry_budget.used == 0
    agent.reset()
    assert agent.refusal_retry_budget.used == 0


@pytest.mark.parametrize('status', [401, 403, 402])
def test_real_auth_and_billing_failures_do_not_enter_refusal_retry(endpoint, status):
    responses, requests, waits = endpoint
    responses.append((status, json.dumps({'error': {'code': status, 'message': 'not authorized'}}).encode()))
    with pytest.raises(openai.APIStatusError):
        call([])
    assert len(requests) == 1 and not waits


def test_rate_limit_uses_transient_backoff_and_does_not_spend_refusal_quota(endpoint):
    responses, _, waits = endpoint
    responses.extend([(429, b'{"error":{"message":"rate limit"}}'),
                      (200, sse(event('{}', finish='stop')))])
    budget = RefusalRetryBudget()
    assert call([], refusal_retry_budget=budget) == {}
    assert len(waits) == 1 and 2.5 <= waits[0] <= 7.5 and budget.used == 0


@pytest.mark.parametrize('finish', ['content_filter', 'SAFETY'])
def test_filtered_finish_never_executes_valid_looking_partial_json(endpoint, finish):
    responses, _, _ = endpoint
    responses.append((200, sse(event(ACTION, finish=finish))))
    with pytest.raises(ProviderRefusalError):
        call([], refusal_retry={'delays_seconds': []})


def test_diagnostics_redact_credentials_and_keep_bounded_partial_output(endpoint):
    responses, _, _ = endpoint
    responses.append(refusal(body={'code': 403, 'message': 'SAFETY',
        'metadata': {'api_key': 'sk-unit-secret', 'raw': 'Bearer abcdef sk-unit-secret'}},
        partial='sk-unit-secret' + 'x' * 10000))
    records = []
    with pytest.raises(ProviderRefusalError):
        call(records, refusal_retry={'delays_seconds': []})
    diagnostic = records[-1]['diagnostics']
    assert 'sk-unit-secret' not in json.dumps(diagnostic)
    assert 'abcdef' not in json.dumps(diagnostic)
    assert len(diagnostic['partial_text']) <= 8192
    assert diagnostic['partial_text_truncated']


def test_no_retry_when_delay_would_cross_decision_deadline(endpoint):
    responses, requests, waits = endpoint
    responses.append(refusal())
    with pytest.raises(ProviderRefusalError, match='decision_deadline'):
        call([], total_timeout_s=1)
    assert len(requests) == 1 and not waits


def test_retry_oversleep_cannot_start_another_request(endpoint, monkeypatch):
    responses, requests, _ = endpoint
    responses.append(refusal())
    clock = [0.0]
    monkeypatch.setattr(model_client.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(model_client.time, 'sleep', lambda _: clock.__setitem__(0, 1801))
    with pytest.raises(ProviderRefusalError, match='decision_deadline'):
        call([])
    assert len(requests) == 1


def test_shared_deadline_reaches_transport_without_changing_request_body():
    from pbench.harnesses.common import model_stream
    hooks = transport_hooks(1800)
    request = httpx.Request('POST', 'https://test', extensions={'timeout': {'read': 600, 'connect': 10}})
    deadline = model_stream.time.monotonic() + 2
    with generation_deadline(deadline):
        hooks['request'][0](request)
    assert request.extensions['pbench_deadline'] == deadline
    assert 0 < request.extensions['timeout']['read'] <= 2
    outside = httpx.Request('POST', 'https://test')
    hooks['request'][0](outside)
    assert 'pbench_deadline' not in outside.extensions


@pytest.mark.parametrize('policy', [
    {'delays_seconds': [1, 2, 3]}, {'delays_seconds': [-1]},
    {'delays_seconds': [float('nan')]}, {'jitter_seconds': float('inf')},
    {'max_run_retries': 5}, {'max_run_retries': True}, {'version': 2}, {'unknown': 1},
])
def test_retry_policy_rejects_invalid_or_unbounded_values(policy):
    with pytest.raises(ValueError):
        resolve_refusal_retry_policy(policy)


def test_runner_retries_without_consuming_game_step_or_executing_partial_action(endpoint, tmp_path):
    from pbench.experiments.runner import ExpRunner
    from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config
    responses, requests, _ = endpoint
    responses.extend([refusal(), (200, sse(event(ACTION, finish='stop')))])
    runtime, clock = Runtime(), Clock()
    run = ExpRunner(runtime, make_config(tmp_path), agent=NativeAgent(api_key='sk-unit-secret'),
                    monotonic=clock, agent_env_factory=lambda r, c, e: AgentEnvironment(r, c, e, clock))
    try:
        run.start()
        decision = run.infer_action()
        assert decision.action is not None
        assert run.env_step == 0 and run.agent_step == 1
        assert run.model_call_count == 1
        assert run.current_observation.remaining_interactions == 300
        assert len(requests) == 2
    finally:
        run.stop()
