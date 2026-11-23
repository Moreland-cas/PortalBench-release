"""Opt-in annotation compatibility preserves actions and memory isolation."""
import json
import numpy as np
import pytest
from jsonschema import Draft202012Validator

from pbench.harnesses.base import HarnessConfig
from pbench.harnesses.common.model_settings import resolve_model_settings, model_request_kwargs
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent, create_agent
from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
from tests.baselines.test_vlm_native import FakeLlm, observation


@pytest.mark.parametrize('grounded', [False, True])
@pytest.mark.parametrize('memory', [False, True])
def test_notes_contract_and_wire_schema(grounded, memory):
    agent = NativeAgent(anti_distillation=True, grounded_control=grounded,
                        memory_budget=MemoryBudget(enabled=memory),
                        model_name='anthropic/claude-opus-5.5',
                        response_format={'type': 'json_schema', 'strict': True})
    assert '`reasoning`' not in agent.system_prompt
    assert '"reasoning"' not in agent.system_prompt
    assert 'Keep it under 300 characters' in agent.system_prompt
    assert 'not executed' in agent.system_prompt
    value = {'observation': 'clear', 'notes': None,
             'actions': [{'name': 'wait', 'arguments': {'seconds': 0.1}}]}
    if memory: value['memory'] = None
    wire = Draft202012Validator(agent.request_response_format['json_schema']['schema'])
    for note in [None, '', 'Check the result.']:
        value['notes'] = note
        assert wire.is_valid(value)
        assert agent._parse_decision(value)[1] == ''
    bad = {**value, 'reasoning': 'legacy'}
    assert not wire.is_valid(bad)
    assert agent._parse_decision(bad)[0] is None
    assert agent._parse_decision({**value, 'notes': 1})[0] is None


def test_notes_are_logged_but_not_executed_or_carried():
    marker = 'UNIQUE_NOTES_MUST_NOT_PERSIST'
    response = {'observation': 'clear', 'notes': marker,
                'actions': [{'name': 'wait', 'arguments': {'seconds': 0.1}}],
                'memory': {'text': 'persistent fact', 'images': []}}
    llm = FakeLlm([response, {**response, 'notes': None, 'memory': None}])
    agent = NativeAgent(anti_distillation=True, llm_callable=llm)
    obs = observation(np.zeros((8, 12, 3), dtype=np.uint8))
    batch = agent(obs)
    assert len(batch.actions) == 1 and batch.actions[0].name == 'wait'
    assert agent.last_raw_response['notes'] == marker
    assert agent.last_memory_update == response['memory']
    agent(obs)
    assert marker not in json.dumps(llm.calls[1], default=str)
    assert agent.last_memory_update is None


def test_flag_defaults_validation_and_agent_factory():
    assert resolve_model_settings({})['anti_distillation'] is False
    assert 'reasoning' in NativeAgent().output_schema['properties']
    assert 'notes' not in NativeAgent().output_schema['properties']
    for invalid in ['true', 1, None]:
        with pytest.raises(ValueError, match='anti_distillation'):
            resolve_model_settings({'anti_distillation': invalid})
    # The flag configures the harness; it is never an unknown provider argument.
    assert 'anti_distillation' not in model_request_kwargs({'anti_distillation': True})
    agent = create_agent(HarnessConfig(method='pbench_baseline_harness',
                                      settings={'model': {'anti_distillation': True}}))
    assert agent.anti_distillation and 'notes' in agent.output_schema['properties']
