"""Regression tests for slow feedback in a serial game-control loop."""
from types import SimpleNamespace

import pytest

from pbench.control import GameController
from pbench.control.actions.execution import ActionDispatch
from pbench.control.controller import movement, world_queries


POSE = ('{"ok":true,"view_ready":true,"origin":[0,0,0],'
        '"angles":[0,0,0],"eye_position":[0,0,64],"eye_angles":[0,0,0]}')
UNAVAILABLE_POSE = '{"ok":true,"view_ready":false}'
POSE_COMMAND = "script printl(PBench.ApiControl.PoseJson())"


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(now=0.0, sleeps=[])
    def sleep(seconds):
        state.sleeps.append(seconds)
        state.now += seconds
    monkeypatch.setattr(movement.time, "monotonic", lambda: state.now)
    monkeypatch.setattr(movement.time, "sleep", sleep)
    return state


def test_healthy_pose_reads_use_one_command_and_fresh_feedback(fake_control, clock):
    commands = []
    def command(text, timeout):
        commands.append(text)
        return POSE.replace('"origin":[0,0,0]', f'"origin":[{len(commands)},0,0]')
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    assert controller.read_pose().origin == (1, 0, 0)
    assert controller.read_pose().origin == (2, 0, 0)
    assert commands == [POSE_COMMAND, POSE_COMMAND]


def test_pose_transport_timeout_does_not_trigger_view_repair(fake_control, clock, monkeypatch):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS", ((0.5, 0), (1, 0.1)))
    commands = []
    def command(text, timeout):
        commands.append(text)
        if len(commands) == 1:
            clock.now += timeout
            raise TimeoutError("transport delayed")
        return POSE
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    assert controller.read_pose().origin == (0, 0, 0)
    assert commands == [POSE_COMMAND, POSE_COMMAND]


def test_read_pose_retries_view_repair_after_ensure_timeout(fake_control, clock, monkeypatch):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS",
                        ((0.5, 0), (0.5, 0.1), (1, 0.1)))
    commands, retries = [], []
    def command(text, timeout):
        commands.append(text)
        if len(commands) == 1:
            return UNAVAILABLE_POSE
        if len(commands) == 2:
            clock.now += timeout
            raise TimeoutError("Ensure was delayed")
        if "IsReady" in text:
            return "1"
        return POSE
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    pose = controller.read_pose(deadline=1.5, on_retry=lambda: retries.append(clock.now))
    assert pose.origin == (0, 0, 0)
    assert commands[0] == POSE_COMMAND
    assert commands.count("script PBench.PlayerView.Ensure()") == 2
    assert len(retries) == 2
    assert clock.now == pytest.approx(0.7)


def test_readiness_and_pose_share_the_action_deadline(fake_control, clock, monkeypatch):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS", ((1, 0), (1, 0)))
    commands = []
    def command(text, timeout):
        commands.append((text, timeout))
        if len(commands) == 1:
            clock.now += 0.1
            return UNAVAILABLE_POSE
        clock.now += 0.15
        if "IsReady" in text:
            return "1"
        if "PoseJson" in text:
            clock.now += timeout - 0.15
            raise TimeoutError("slow pose")
        return ""
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    with pytest.raises(TimeoutError, match="PoseJson unresponsive"):
        controller.read_pose(deadline=0.5)
    assert clock.now == pytest.approx(0.5)
    assert [timeout for _, timeout in commands] == pytest.approx([0.5, 0.4, 0.25, 0.1])


def test_pose_without_view_wait_never_repairs_tracker(fake_control, clock, monkeypatch):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS", ((0.5, 0), (1, 0)))
    commands = []
    def command(text, timeout):
        commands.append(text)
        return UNAVAILABLE_POSE
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    with pytest.raises(TimeoutError):
        controller.read_pose(wait_for_view=False)
    assert commands == [POSE_COMMAND, POSE_COMMAND]


def test_pose_backoff_cannot_overrun_deadline(fake_control, clock, monkeypatch):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS", ((0.1, 0), (1, 0.5)))
    commands = []
    def command(text, timeout):
        commands.append(text)
        clock.now += timeout
        raise TimeoutError("slow pose")
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    with pytest.raises(TimeoutError):
        controller.read_pose(wait_for_view=False, deadline=0.25)
    assert len(commands) == 1
    assert clock.now == pytest.approx(0.25)
    assert clock.sleeps == pytest.approx([0.15])


@pytest.mark.parametrize("error", [ConnectionError("closed"), ValueError("bad JSON")])
def test_pose_does_not_retry_connection_or_protocol_errors(fake_control, clock, error):
    calls = []
    def command(text, timeout):
        calls.append(text)
        raise error
    controller = GameController(fake_control, SimpleNamespace(command=command),
                                ensure_vscript=False)
    with pytest.raises(type(error)):
        controller.read_pose(wait_for_view=False)
    assert len(calls) == 1
    assert clock.sleeps == []


@pytest.mark.parametrize("operation", ["move_to", "align_pose"])
def test_late_pose_never_causes_input_or_success(controller, fake_control, clock,
                                                monkeypatch, operation):
    def read_pose(**kwargs):
        assert kwargs["deadline"] == pytest.approx(0.1)
        clock.now = 2.0
        return SimpleNamespace(origin=(0, 0, 0), eye_angles=(0, 0, 0))
    monkeypatch.setattr(controller, "read_pose", read_pose)
    kwargs = {"yaw_deg": 0} if operation == "align_pose" else {}
    result = getattr(controller, operation)(
        (1000, 0, 0), terminal_condition=lambda _: True, timeout_s=0.1, **kwargs)
    assert not result.ok
    assert "timed out" in result.reason
    assert fake_control.calls == []


@pytest.mark.parametrize("operation", ["move_to", "align_pose"])
def test_movement_releases_held_keys_before_pose_backoff(controller, fake_control,
                                                        clock, monkeypatch, operation):
    monkeypatch.setattr(world_queries, "POSE_QUERY_ATTEMPTS", ((0.1, 0), (0.2, 0.1)))
    query_count = 0
    def command(text, timeout):
        nonlocal query_count
        if "IsReady" in text:
            return "1"
        if "PoseJson" not in text:
            return ""
        query_count += 1
        if query_count == 2:
            assert fake_control.calls[-1][0].startswith("start_moving_")
            clock.now += timeout
            raise TimeoutError("feedback delayed while moving")
        if query_count == 3:
            assert fake_control.calls[-1][0].startswith("end_moving_")
            assert clock.sleeps[-1] == pytest.approx(0.1)
        return POSE
    controller.console = SimpleNamespace(command=command)
    kwargs = {"yaw_deg": 0} if operation == "align_pose" else {}
    result = getattr(controller, operation)(
        (1000, 0, 0), terminal_condition=lambda _: query_count >= 3,
        timeout_s=3, **kwargs)
    assert result.ok
    assert query_count >= 3
    assert fake_control.calls[-1][0].startswith("end_moving_")


def test_dispatch_runtime_failure_is_not_a_rejected_action(monkeypatch):
    from pbench.control.actions import execution
    def fail(*args, **kwargs):
        raise TimeoutError("pose unavailable after input")
    monkeypatch.setattr(execution, "dispatch_egocentric", fail)
    result = ActionDispatch(SimpleNamespace()).execute({"name": "wait", "arguments": {"seconds": 1}})
    assert not result.ok
    assert not result.rejected
    assert "action execution failed" in result.reason
