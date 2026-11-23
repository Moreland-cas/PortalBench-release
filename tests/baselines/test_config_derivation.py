"""Agent creation and recorded policy share the typed experiment settings."""
from dataclasses import asdict, replace

from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.experiments.run_config import EnvironmentConfig, ExperimentConfig, RunLoopConfig
from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy


def test_programmatic_config_resolves_policy_without_mutating_agent_input(tmp_path):
    agent = AgentConfig(method="pbench_baseline_harness", goal="solve", settings={"memory_budget": {"enabled": False}})
    config = ExperimentConfig(runtime_config=tmp_path / "runtime.yaml",
                              environment=EnvironmentConfig(map_yaml=tmp_path / "map.yaml"),
                              agent=agent, run=RunLoopConfig(time_limit_seconds=45, max_model_calls=7))
    settings = config.agent.settings
    assert settings["prompt_policy"] == PromptPolicy.from_observation(config.environment.observation)
    assert settings["memory_budget"]["enabled"] is False
    assert settings["time_limit_seconds"] == 45
    assert settings["max_model_calls"] == 7
    assert agent.settings == {"memory_budget": {"enabled": False}}


def test_replacing_run_or_environment_rebuilds_agent_policy(tmp_path):
    from tests.baselines.test_vlm_baseline import experiment_config
    original = experiment_config(tmp_path)
    observation = replace(original.environment.observation, event_feedback=False)
    updated = replace(original,
        environment=replace(original.environment, observation=observation),
        agent=replace(original.agent, settings={**original.agent.settings,
                      "memory_budget": {"enabled": False, "max_chars": 123, "max_images": 3}}),
        run=replace(original.run, time_limit_seconds=33, max_model_calls=4,
                    grounded_control=True, max_actions_per_decision=2, count_agent_time=True))
    settings = updated.agent.settings
    assert settings["memory_budget"] == {"enabled": False, "max_chars": 123,
                                         "max_images": 3}
    assert settings["observation_policy"] == asdict(observation)
    assert "prompt_policy" not in settings
    assert settings["grounded_control"] is True
    assert settings["max_actions_per_decision"] == 2
    assert settings["time_limit_seconds"] == 33
    assert settings["max_model_calls"] == 4
    assert settings["count_agent_time"] is True
    assert original.agent.settings["time_limit_seconds"] == 600


def test_runner_passes_the_recorded_agent_config_to_factory(tmp_path, monkeypatch):
    import pbench.experiments.runner as runner
    from tests.baselines.test_vlm_baseline import (
        FakeAgentEnv, FakeBaselineAgent, FakeBaselineEnv, FakeGameController, experiment_config,
    )
    config = experiment_config(tmp_path)
    received = []
    monkeypatch.setattr(runner, "create_agent", lambda agent_config:
                        (received.append(agent_config), FakeBaselineAgent())[1])
    runner.ExpRunner(FakeBaselineEnv(FakeGameController()), config, agent_env_factory=FakeAgentEnv)
    assert received == [config.agent]
    assert received[0] is config.agent
