"""A different inference strategy must not change environment budget semantics."""
from dataclasses import fields, replace

import pytest

from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.env.benchmark.observation import AgentObservation, ObservationConfig
from pbench.harnesses.base import HarnessResult
from pbench.harnesses.common.trace import emit_model_trace
from pbench.experiments.runner import ExpRunner
from pbench.eval.runlog import parse_run_log
from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config


def test_environment_types_do_not_prescribe_agent_memory():
    names = {f.name for f in fields(AgentObservation)}
    assert not {"memory", "memory_images", "remaining_model_calls"} & names
    assert "remaining_interactions" in names
    assert not any(f.name.startswith("memory") for f in fields(ObservationConfig))


@pytest.mark.parametrize("complete_on_last", [False, True])
@pytest.mark.parametrize("batch_size", [1, 2])
def test_many_model_calls_per_submission_and_last_interaction_completion(tmp_path, complete_on_last, batch_size):
    clock = Clock()
    received = []

    class Environment(AgentEnvironment):
        def step(self, *args, **kwargs):
            result = super().step(*args, **kwargs)
            self.completed = complete_on_last and self.step_count == 2 * batch_size
            return result

    def harness(obs):
        received.append(obs.remaining_interactions)
        assert not hasattr(obs, "memory")
        for _ in range(3):
            emit_model_trace({"type": "model_request"})
            emit_model_trace({"type": "model_response"})
        return HarnessResult(ActionBatch((Action("turn", {"direction": "right", "degrees": 1}),) * batch_size))

    base = make_config(tmp_path)
    config = replace(base, run=replace(base.run, max_interactions=2))
    run = ExpRunner(Runtime(), config, agent=harness, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        Environment(runtime, config, executor, clock))
    try:
        run.start()
        while not run.is_finished:
            run.infer_action()
            run.execute_pending_action()
        result = run.finish()
        assert received == [2, 1]
        assert result["interaction_count"] == 2
        assert result["model_call_count"] == 6
        assert result["stop_reason"] == ("completed" if complete_on_last else "interaction_limit")
        log = parse_run_log(run.log_path)
        assert log.max_interactions == 2 and log.interaction_count == 2
    finally:
        if not run.summary:
            run.stop()


@pytest.mark.parametrize("actions", [None, ActionBatch(()),
    ActionBatch((Action("turn", {"direction": "right", "degrees": 1}),) * 6)])
def test_rejected_submission_consumes_interaction_and_returns_feedback(tmp_path, actions):
    clock = Clock()
    base = make_config(tmp_path)
    config = replace(base, run=replace(base.run, max_interactions=1))
    run = ExpRunner(Runtime(), config,
        agent=lambda obs: HarnessResult(actions, error="invalid submission"), monotonic=clock,
        agent_env_factory=lambda runtime, config, executor:
        AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        decision = run.infer_action()
        assert decision.action is None
        observation = run.execute_pending_action()
        assert run.interaction_count == 1 and run.env_step == 1
        assert run.environment.step_count == 0
        assert observation.last_actions[0]["execution"]["status"] == "rejected"
        assert run.stop_reason == "interaction_limit"
    finally:
        run.stop()


def test_rule_based_harness_needs_no_model_responses(tmp_path):
    clock = Clock()
    base = make_config(tmp_path)
    config = replace(base, run=replace(base.run, max_interactions=1))
    run = ExpRunner(Runtime(), config,
        agent=lambda obs: HarnessResult(ActionBatch((Action("turn", {"direction": "right", "degrees": 1}),))),
        monotonic=clock, agent_env_factory=lambda runtime, config, executor:
        AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        run.infer_action()
        run.execute_pending_action()
        summary = run.finish()
        assert summary["interaction_count"] == 1 and summary["model_call_count"] == 0
        log = parse_run_log(run.log_path)
        assert log.usage.trace_complete and log.usage.calls == 0
    finally:
        if not run.summary:
            run.stop()
