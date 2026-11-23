"""A round must share the experiment's remaining gameplay budget."""
from dataclasses import replace

import pytest

from pbench.control import ControlResult
from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.experiments.runner import ExpRunner, AgentDecision
from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config


@pytest.mark.parametrize("seconds, expected_budgets", [
    (0.8, [1.0, 0.2]),
    (1.0, [1.0]),
])
def test_actions_refresh_remaining_budget(tmp_path, seconds, expected_budgets):
    clock = Clock()

    class Environment(AgentEnvironment):
        game_time = 0.0

        def __init__(self, runtime, config, executor):
            super().__init__(runtime, config, executor, clock)
            self.budgets = []

        def game_time_seconds(self, *, refresh=True):
            return self.game_time

        def step(self, action, *, remaining_seconds=None, resolved=None):
            self.budgets.append(remaining_seconds)
            self.game_time += min(action.arguments["seconds"], remaining_seconds)
            return ControlResult(True, "waited")

    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, time_limit_seconds=1.0))
    run = ExpRunner(Runtime(), config, agent=lambda obs: None,
                    monotonic=clock, agent_env_factory=Environment)
    try:
        run.start()
        run.pending_decision = AgentDecision(
            ActionBatch(tuple(Action("wait", {"seconds": seconds}) for _ in range(2))),
            0.0, {}, run.current_observation.frame_ref)
        run.phase = "action_ready"
        run.execute_pending_action()
        assert run.environment.budgets == pytest.approx(expected_budgets)
        assert run.environment.game_time == pytest.approx(1.0)
        assert run.timed_out
        if seconds == 1.0:
            feedback = run.observation_boundary.pending_action_feedback()
            assert "experiment time budget exhausted" in str(feedback)
    finally:
        run.finish()
