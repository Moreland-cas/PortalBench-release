"""Schema compilation preserves the executable action contract."""
from copy import deepcopy
import json
import pytest
from jsonschema import Draft202012Validator
from pbench.harnesses.common.response_format import build_response_format, resolve_response_format
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
from pbench.harnesses.pbench_baseline_harness.prompts import RESPONSE_FORMAT_CONTRACT
from tests.baselines.test_model_stream import invoke, sse, event


@pytest.mark.parametrize('model', ['anthropic/claude-opus-5.5', 'openai/gpt-6.1-sol', 'moonshotai/kimi-k3'])
@pytest.mark.parametrize('memory', [False, True])
@pytest.mark.parametrize('grounded', [False, True])
def test_actual_action_wire_schema_is_strict_and_valid(model, memory, grounded):
    agent = NativeAgent(model_name=model, grounded_control=grounded,
                        memory_budget=MemoryBudget(enabled=memory),
                        response_format={'type': 'json_schema', 'strict': True})
    schema = agent.request_response_format['json_schema']['schema']
    Draft202012Validator.check_schema(schema)
    def check(node):
        if isinstance(node, dict):
            assert not {'oneOf', 'const', 'default', 'uniqueItems'} & node.keys()
            if node.get('type') == 'object':
                assert node['additionalProperties'] is False
                assert set(node['required']) == set(node['properties'])
            for value in node.values(): check(value)
        elif isinstance(node, list):
            for value in node: check(value)
    check(schema)
    value = {'observation': 'clear', 'reasoning': 'inspect',
             'actions': [{'name': 'wait', 'arguments': {'seconds': 0.1}}]}
    if memory: value['memory'] = {'text': 'test', 'images': [{'life_id': 0, 'env_step': 1}]}
    validator = Draft202012Validator(schema)
    assert validator.is_valid(value)
    bad = deepcopy(value); bad['actions'][0]['arguments']['unexpected'] = True
    assert not validator.is_valid(bad)
    bad = deepcopy(value); bad['actions'][0]['arguments']['seconds'] = '0.1'
    assert not validator.is_valid(bad)
    bad = deepcopy(value); bad['actions'][0]['name'] = 'teleport'
    assert not validator.is_valid(bad)
    bad = deepcopy(value); bad['actions'][0]['name'] = 'jump'
    assert not validator.is_valid(bad)  # jump does not accept wait's seconds.
    assert agent.system_prompt.endswith(RESPONSE_FORMAT_CONTRACT)


def test_strict_format_reaches_sdk_and_trace_without_mutating_schema(monkeypatch):
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
              'required': ['ok'], 'additionalProperties': False}
    original = deepcopy(schema)
    _, requests, records = invoke(monkeypatch, [(200, sse(event('{"ok":true}', finish='stop')))],
        response_format={'type': 'json_schema', 'strict': True}, output_schema=schema)
    assert schema == original
    assert requests[0]['response_format']['json_schema']['strict'] is True
    assert records[0]['request']['response_format'] == requests[0]['response_format']


@pytest.mark.parametrize('policy', ['json_schema', {}, {'type': 'json_schema'},
    {'type': 'json_schema', 'strict': False}, {'type': 'json_object', 'strict': True}])
def test_invalid_output_policies_fail_locally(policy):
    with pytest.raises(ValueError, match='response_format'): resolve_response_format(policy)


def test_strict_requires_callers_schema():
    with pytest.raises(ValueError, match='output_schema'):
        build_response_format({'type': 'json_schema', 'strict': True})
