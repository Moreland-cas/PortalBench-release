"""Service failures preserve benchmark opportunities and have bounded recovery."""
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
import random

import httpx
import openai
import pytest

from pbench.harnesses.common import model_client, transport_retry
from pbench.harnesses.common.trace import record_model_calls


def status_error(status=429, header=None):
    response = httpx.Response(status, request=httpx.Request('POST', 'https://test'),
                              headers={} if header is None else {'Retry-After': header})
    return openai.APIStatusError('unavailable', response=response, body={})


@pytest.mark.parametrize('value, expected', [('120', 120), ('0', 0), ('-3', 0),
    ('nan', None), ('inf', None), ('bad header', None), (None, None)])
def test_retry_after_seconds_parsing(value, expected):
    assert transport_retry.retry_after_seconds(status_error(header=value)) == expected


def test_retry_after_http_date():
    header = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
    assert 118 <= transport_retry.retry_after_seconds(status_error(header=header)) <= 120


def test_delay_bounds_and_rng_is_independent_of_experiment_seed():
    state = random.getstate()
    for index, base in enumerate((5, 15, 30, 60, 120, 180, 300)):
        assert .5 * base <= transport_retry.retry_delay(index, 5) <= 1.5 * base
    assert random.getstate() == state
    assert transport_retry.retry_delay(0, 5, 120) >= 120


def test_default_eight_attempts_identical_payload_and_terminal_error(monkeypatch):
    requests, records, waits = [], [], []
    monkeypatch.setattr(model_client, '_shared_client', lambda *a: object())
    monkeypatch.setattr(model_client.time, 'sleep', waits.append)

    def fail(client, request, progress):
        requests.append(request)
        raise status_error()

    monkeypatch.setattr(model_client, 'receive_generation', fail)
    with record_model_calls(records.append), pytest.raises(model_client.RecoverableModelError) as error:
        model_client.call_llm('test', 'system', 'user', api_key='test')
    assert len(requests) == 8 and len(waits) == 7
    assert error.value.category == 'rate_limit' and error.value.reason == 'retry_limit'
    assert records[-1]['recovery'] == 'stop_run'
    assert records[-1]['service_stop_reason'] == 'retry_limit'
    assert all('request_fingerprint' not in e for e in records)
    assert not any(e['type'] == 'model_response' for e in records)
    assert len([e for e in records if e['type'] == 'model_retry_wait']) == 7


def test_retry_after_beyond_deadline_stops_without_early_request(monkeypatch):
    requests, waits, records = [], [], []
    monkeypatch.setattr(model_client, '_shared_client', lambda *a: object())
    monkeypatch.setattr(model_client.time, 'sleep', waits.append)

    def fail(client, request, progress):
        requests.append(request)
        raise status_error(header='3600')

    monkeypatch.setattr(model_client, 'receive_generation', fail)
    with record_model_calls(records.append), pytest.raises(model_client.RecoverableModelError) as error:
        model_client.call_llm('test', 'system', 'user', api_key='test', total_timeout_s=1800)
    assert len(requests) == 1 and not waits
    assert error.value.reason == 'decision_deadline'
    assert records[-1]['retry_after_seconds'] == 3600


def test_harness_json_exception_is_not_service_failure():
    import json
    assert model_client.service_error_category(json.JSONDecodeError('bad', '', 0)) is None
    assert model_client.service_error_category(status_error(401)) == 'authentication_or_permission'
