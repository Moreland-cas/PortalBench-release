"""New live/final timing fields must agree with the original trace evidence."""
import pytest

from pbench.experiments.runner import ExpRunner
from pbench.harnesses.base import HarnessResult
from pbench.harnesses.common.trace import emit_model_trace
from tests.support.experiment import AgentEnvironment, Clock, Runtime, make_config


@pytest.mark.parametrize("invalid_output", [False, True])
def test_runner_separates_failed_request_backoff_and_completed_response(tmp_path, invalid_output):
    clock = Clock()

    def agent(observation):
        clock.now += 2
        emit_model_trace({"type": "model_error", "api_seconds": 2,
                          "response_complete": False, "error_category": "transport_timeout"})
        clock.now += 3  # Backoff.
        clock.now += 5
        emit_model_trace({"type": "model_response", "api_seconds": 5})
        if invalid_output:
            emit_model_trace({"type": "model_error", "api_seconds": 0,
                              "response_complete": True, "error_category": "invalid_json"})
        return HarnessResult(actions=None, error="invalid JSON" if invalid_output else "")

    run = ExpRunner(Runtime(), make_config(tmp_path), agent=agent, monotonic=clock,
                    agent_env_factory=lambda runtime, config, executor:
                    AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        run.infer_action()
        assert run.snapshot()["model_response_seconds"] == 5
        assert run.snapshot()["model_request_recovery_seconds"] == 10
        run.execute_pending_action()
        summary = run.stop()
        assert summary["model_response_seconds"] == 5
        assert summary["model_request_recovery_seconds"] == summary["model_inference_seconds"] == 10
        assert summary["model_api_seconds"] == 7
        assert summary["model_call_count"] == summary["interaction_count"] == 1
    finally:
        run.stop()


def test_exhausted_network_retries_record_only_operational_time(tmp_path):
    from pbench.harnesses.common.model_client import RecoverableModelError
    clock = Clock()

    def agent(observation):
        clock.now += 2
        emit_model_trace({"type": "model_error", "api_seconds": 2, "response_complete": False})
        clock.now += 3
        clock.now += 4
        emit_model_trace({"type": "model_error", "api_seconds": 4, "response_complete": False})
        raise RecoverableModelError('transport_timeout')

    run = ExpRunner(Runtime(), make_config(tmp_path), agent=agent, monotonic=clock,
                    agent_env_factory=lambda runtime, config, executor:
                    AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        with pytest.raises(RecoverableModelError) as error:
            run.infer_action()
        summary = run.fail(error.value)
        assert summary['status'] == 'model_service_error'
        from pbench.eval.runlog import load_run_log
        from pbench.eval.aggregates.budget import run_budget
        from pbench.experiments.status import _exit_code, EXIT_MODEL_SERVICE_ERROR
        assert run_budget(load_run_log(run.run_dir))['termination_category'] == 'infrastructure_error'
        assert _exit_code(summary['status']) == EXIT_MODEL_SERVICE_ERROR
        assert run.env_step == 0
        assert summary["model_response_seconds"] == 0
        assert summary["model_request_recovery_seconds"] == 9
        assert summary["model_api_seconds"] == 6
        assert summary["interaction_count"] == summary["model_call_count"] == 0
    finally:
        run.stop()


def test_provider_refusal_is_service_failure_in_runner_and_metrics(tmp_path):
    from pbench.harnesses.common.model_recovery import ProviderRefusalError
    from pbench.eval.runlog import load_run_log
    from pbench.eval.aggregates.outcome import summarize_outcome
    from pbench.eval.aggregates.budget import run_budget
    from pbench.experiments.status import _exit_code, EXIT_MODEL_SERVICE_ERROR
    clock = Clock()

    def agent(observation):
        raise ProviderRefusalError('decision_retry_limit')

    run = ExpRunner(Runtime(), make_config(tmp_path), agent=agent, monotonic=clock,
                    agent_env_factory=lambda runtime, config, executor:
                    AgentEnvironment(runtime, config, executor, clock))
    try:
        run.start()
        with pytest.raises(ProviderRefusalError) as caught:
            run.infer_action()
        summary = run.fail(caught.value)
        assert summary['status'] == 'model_service_error'
        assert summary['error']['category'] == 'provider_refusal'
        assert summary['error']['recovery_stop_reason'] == 'decision_retry_limit'
        assert _exit_code(summary['status']) == EXIT_MODEL_SERVICE_ERROR
        assert run.env_step == run.model_call_count == run.interaction_count == 0
        log = load_run_log(run.run_dir)
        assert run_budget(log)['termination_category'] == 'infrastructure_error'
        outcome = summarize_outcome([log])
        assert outcome['agent_error_types'] == outcome['agent_error_phases'] == {}
        assert outcome['model_service_error_categories'] == {'provider_refusal': 1}
    finally:
        run.stop()
