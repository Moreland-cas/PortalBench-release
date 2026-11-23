"""Shared action budgets across composite phases, I/O and cleanup."""
from types import MethodType, SimpleNamespace

import pytest

from pbench.control import Action, ActionExecutor, ControlConfig, ControlResult
from pbench.control.common.execution_context import (
    ExecutionContext, ExecutionStopped, check_execution,
    execution_command, execution_sleep,
)
from pbench.env.input import KeyboardMouseController


@pytest.fixture
def clock(monkeypatch):
    import time
    state = SimpleNamespace(now=0.0)
    monkeypatch.setattr(time, "monotonic", lambda: state.now)
    monkeypatch.setattr(time, "sleep", lambda seconds: setattr(state, "now", state.now + seconds))
    return state


def test_composite_stages_share_budget_and_skip_late_interaction(clock):
    calls = []

    def pickup(**kwargs):
        calls.append("approach")
        execution_sleep(0.15)
        calls.append("aim")
        execution_sleep(0.15)
        calls.append("E")
        return ControlResult(True)

    controller = SimpleNamespace(
        config=ControlConfig(), resolve_frame_id=lambda label: object(),
        approach_and_pick_up=pickup,
    )
    result = ActionExecutor(controller).execute(
        Action("approach_and_pick_up", {"obj_frame_id": 1}), remaining_seconds=0.2)
    assert not result.ok and "budget exhausted" in result.reason
    assert calls == ["approach", "aim"]
    assert clock.now == pytest.approx(0.2)
    check_execution()  # The expired action context must not leak.


def test_view_actions_use_same_deadline(clock):
    controller = SimpleNamespace(turn=lambda *args: execution_sleep(10))
    result = ActionExecutor(controller).execute(
        Action("turn", {"direction": "left", "degrees": 90}), remaining_seconds=0.2)
    assert not result.ok and clock.now == pytest.approx(0.2)


def test_resolved_navigation_includes_leveling_in_total_budget(clock):
    from pbench.control.actions.resolution import ResolvedAction
    from pbench.control.controller.movement import navigate_to_world_target

    calls = []

    def level(**kwargs):
        calls.append("level")
        execution_sleep(0.05)
        return ControlResult(True)

    def walk(*args, **kwargs):
        calls.append("walk")
        execution_sleep(0.1)
        return ControlResult(True)

    controller = SimpleNamespace(config=ControlConfig(), level_view=level, move_to=walk)
    controller.navigate_to_world_target = MethodType(navigate_to_world_target, controller)
    action = Action("move_to_image_point", {"image_xy": [0.5, 0.5]})
    result = ActionExecutor(controller).execute(
        action, remaining_seconds=0.12,
        resolved=ResolvedAction(action, world_target=(100, 0, 0)))
    assert not result.ok and "budget exhausted" in result.reason
    assert calls == ["level", "walk"]
    assert clock.now == pytest.approx(0.12)


def test_query_timeout_is_remaining_budget_and_late_response_is_rejected(clock):
    observed = []

    def command(text, *, timeout):
        observed.append(timeout)
        clock.now += 0.2  # Simulate transport returning later than requested.
        return "late result"

    with pytest.raises(ExecutionStopped):
        with ExecutionContext(deadline=0.1).activate():
            execution_command(SimpleNamespace(command=command), "query", timeout=1)
    assert observed == [pytest.approx(0.1)]


def test_query_keeps_shorter_local_timeout(clock):
    with ExecutionContext(deadline=1).activate():
        result = execution_command(
            SimpleNamespace(command=lambda text, **kwargs: kwargs["timeout"]),
            "query", timeout=0.05)
    assert result == 0.05


def test_input_pulse_releases_on_budget_expiry(clock):
    calls = []
    backend = SimpleNamespace(
        key_down=lambda key: calls.append(("down", key)),
        key_up=lambda key: calls.append(("up", key)),
    )
    controller = KeyboardMouseController(backend)
    with pytest.raises(ExecutionStopped):
        with ExecutionContext(deadline=0.03).activate():
            controller.jump()
    assert calls == [("down", "space"), ("up", "space")]
    assert clock.now == pytest.approx(0.03)


def test_cancellation_does_not_require_expired_budget(clock):
    context = ExecutionContext(deadline=10, should_abort=lambda: "player died" if clock.now >= 0.04 else None)
    with pytest.raises(ExecutionStopped, match="player died"):
        with context.activate():
            execution_sleep(1)
    assert clock.now == pytest.approx(0.04)


def test_cancellation_engine_queries_do_not_recurse(clock):
    console = SimpleNamespace(command=lambda text, **kwargs: "ok")
    calls = []

    def poll():
        calls.append(execution_command(console, "poll", timeout=1))

    with ExecutionContext(deadline=1, should_abort=poll).activate():
        execution_command(console, "action query", timeout=1)
    assert calls


def test_unscoped_python_calls_remain_unbounded(clock):
    execution_sleep(2)
    assert clock.now == 2
