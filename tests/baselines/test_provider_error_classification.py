import httpx
import openai
import pytest

from pbench.harnesses.common.model_client import classify_model_error
from pbench.harnesses.common.model_recovery import ProviderRefusalError
from pbench.harnesses.common.model_stream import ModelStreamAPIError
from tests.baselines.test_model_stream import invoke, sse


@pytest.mark.parametrize('status,body,expected', [
    (400, {'error': {'code': 'content_policy_violation'}}, ('provider_refusal', False)),
    (403, {'error': {'code': 'content_policy_violation'}}, ('provider_refusal', False)),
    (400, {'error': {'message': 'Invalid prompt: your prompt was flagged as potentially violating our usage policy'}}, ('provider_refusal', False)),
    (400, {'error': {'message': 'Unknown parameter'}}, ('request_configuration', False)),
    (401, {'error': {'message': 'Invalid key'}}, ('authentication_or_permission', False)),
    (403, {'error': {'message': 'Not authorized'}}, ('authentication_or_permission', False)),
    (403, {'error': {'message': 'SAFETY'}}, ('provider_refusal', False)),
    (403, {'error': {'code': 'SAFETY'}}, ('provider_refusal', False)),
    (401, {'error': {'message': 'SAFETY'}}, ('authentication_or_permission', False)),
    (429, {'error': {'code': 'insufficient_quota'}}, ('billing', False)),
    (429, {'error': {}}, ('rate_limit', True)),
    (503, {'error': {}}, ('provider_unavailable', True)),
])
def test_provider_error_categories(status, body, expected):
    response = httpx.Response(status, request=httpx.Request('POST', 'https://test/v1'))
    exc = openai.APIStatusError('provider error', response=response, body=body)
    assert classify_model_error(exc) == expected


def test_stream_refusal_preserves_structured_error():
    exc = ModelStreamAPIError(400, {'code': 'content_filter', 'message': 'blocked'})
    assert classify_model_error(exc) == ('provider_refusal', False)
    assert exc.body['error']['message'] == 'blocked'


def test_bare_sdk_safety_error_is_recognized():
    exc = openai.APIError('SAFETY', request=httpx.Request('POST', 'https://test/v1'), body=None)
    assert classify_model_error(exc) == ('provider_refusal', False)


def test_refusal_retries_can_be_disabled_in_real_sdk_transport(monkeypatch):
    # Only one response is available: a retry would fail the test.
    with pytest.raises(ProviderRefusalError, match='decision_retry_limit'):
        invoke(monkeypatch, [(200, sse({'error': {'code': 'content_filter', 'message': 'blocked'}}))],
               refusal_retry={'delays_seconds': []})
