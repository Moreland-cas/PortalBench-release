"""Bounded recovery of interrupted reads, without publishing partial state."""
import copy
import json
from types import SimpleNamespace

import pytest

from pbench.control import GameController
from pbench.control.common.execution_context import ExecutionContext, ExecutionStopped
from pbench.control.perception import queries
from pbench.control.perception.protocol import (
    SegmentationQuerySuspended, extract_instance_bbox_batch,
)
from tests.support.perception import batch, entity


@pytest.fixture
def clock(monkeypatch):
    import time
    state = SimpleNamespace(now=0.0)
    monkeypatch.setattr(time, "monotonic", lambda: state.now)
    monkeypatch.setattr(time, "sleep", lambda seconds: setattr(state, "now", state.now + seconds))
    return state


@pytest.mark.parametrize("ready_after_timeout", [True, False])
def test_ensure_timeout_checks_readiness_before_replay(fake_control, clock, ready_after_timeout):
    calls = []
    def command(text, timeout):
        calls.append(text)
        if len(calls) == 1:
            clock.now += timeout
            raise TimeoutError("ambiguous acknowledgement")
        if "IsReady" in text:
            return "1" if ready_after_timeout or len(calls) >= 4 else "0"
        return ""
    controller = GameController(fake_control, SimpleNamespace(command=command), ensure_vscript=False)
    controller._wait_for_player_view_ready()
    assert "IsReady" in calls[1]
    assert calls.count("script PBench.PlayerView.Ensure()") == (1 if ready_after_timeout else 2)
    assert clock.now < 5


def test_ensure_persistent_timeout_is_bounded(fake_control, clock):
    calls = []
    def command(text, timeout):
        calls.append(text)
        clock.now += timeout
        raise TimeoutError("stalled")
    controller = GameController(fake_control, SimpleNamespace(command=command), ensure_vscript=False)
    with pytest.raises(TimeoutError, match="deadline/retry limit"):
        controller._wait_for_player_view_ready()
    assert clock.now == pytest.approx(5)
    assert calls.count("script PBench.PlayerView.Ensure()") <= 3


def test_ensure_respects_action_deadline(fake_control, clock):
    calls = []
    def command(text, timeout):
        calls.append(timeout)
        clock.now += timeout
        raise TimeoutError("stalled")
    controller = GameController(fake_control, SimpleNamespace(command=command), ensure_vscript=False)
    with pytest.raises(ExecutionStopped):
        with ExecutionContext(deadline=0.2).activate():
            controller._wait_for_player_view_ready()
    assert calls == [pytest.approx(0.2)]
    assert clock.now == pytest.approx(0.2)


def test_ensure_does_not_retry_closed_transport(fake_control):
    calls = []
    def command(text, timeout):
        calls.append(text)
        raise ConnectionError("closed")
    controller = GameController(fake_control, SimpleNamespace(command=command), ensure_vscript=False)
    with pytest.raises(ConnectionError):
        controller._wait_for_player_view_ready()
    assert len(calls) == 1


def test_controller_bootstrap_recovers_ensure_timeout(fake_control, clock):
    ensures = 0
    def command(text, timeout=5.0):
        nonlocal ensures
        if text == "script PBench.PlayerView.Ensure()":
            ensures += 1
            if ensures == 1:
                clock.now += timeout
                raise TimeoutError("bootstrap delayed")
        return "1" if "IsReady" in text else ""
    GameController(fake_control, SimpleNamespace(command=command))
    assert ensures == 2
    assert clock.now == pytest.approx(1)


@pytest.mark.parametrize("output", [
    batch(entity(), error="Script terminated by SQQuerySuspend"),
    batch(entity()).removesuffix("__PBENCH_INSTANCE_BBOX_END__") + "Script terminated by SQQuerySuspend",
    "Script terminated by SQQuerySuspend",
])
def test_suspend_parser_discards_partial_output(output):
    with pytest.raises(SegmentationQuerySuspended):
        extract_instance_bbox_batch(output)


def install_fault(monkeypatch, console, fault):
    original = console.command
    calls = []
    def command(text, **kwargs):
        method, encoded = text.removeprefix("script PBench.Segmentation.").split("(", 1)
        args = json.loads("[" + encoded[:-1] + "]")
        calls.append((method, args, kwargs["timeout"]))
        response = fault(method, args)
        return original(text, **kwargs) if response is None else response
    monkeypatch.setattr(console, "command", command)
    return calls


@pytest.mark.parametrize("method,count", [("Read", 4), ("Trace", 2), ("Read", 1), ("Trace", 1)])
def test_suspended_query_reassembles_complete_snapshot(observation, monkeypatch, method, count):
    controller, console = observation
    console.entities = [entity(index=42 + i) for i in range(count)]
    baseline = controller.get_scene_perception((640, 360))
    baseline_cache = copy.deepcopy(controller.perception._scene_geometry_cache)
    interrupted = False
    def fault(current, args):
        nonlocal interrupted
        if current == method and not interrupted:
            interrupted = True
            # This deliberately corrupt partial item must never be published.
            return batch({"entity_index": -999}, error="Script terminated by SQQuerySuspend")
    calls = install_fault(monkeypatch, console, fault)
    result = controller.get_scene_perception((640, 360))
    assert result["objects"] == baseline["objects"]
    assert result["_identity_registry"] == baseline["_identity_registry"]
    assert controller.perception._scene_geometry_cache == baseline_cache
    assert controller.perception.metrics["suspension_recoveries"] == 1
    relevant = [args for current, args, _ in calls if current == method]
    if method == "Read" and count > 1:
        assert [(args[1], args[2]) for args in relevant] == [(0, 4), (0, 2), (2, 2)]
        assert len({(args[0], args[3]) for args in relevant}) == 1
    elif count > 1:
        assert [len(args[1]) for args in relevant] == [2, 1, 1]
        assert relevant[1][1] + relevant[2][1] == relevant[0][1]
    else:
        assert relevant[0] == relevant[1]
    assert calls[-1][0] == "Finish"


@pytest.mark.parametrize("method", ["Read", "Trace"])
def test_persistent_suspension_keeps_published_state(observation, monkeypatch, method):
    controller, console = observation
    controller.get_scene_perception((640, 360))
    cache = copy.deepcopy(controller.perception._scene_geometry_cache)
    latest = copy.deepcopy(controller.perception._latest_segmentation)
    calls = install_fault(monkeypatch, console, lambda current, args:
                          batch(error="Script terminated by SQQuerySuspend") if current == method else None)
    with pytest.raises(SegmentationQuerySuspended, match="retry limit exhausted"):
        controller.get_scene_perception((640, 360))
    assert sum(current == method for current, *_ in calls) == 5
    assert controller.perception._scene_geometry_cache == cache
    assert controller.perception._latest_segmentation == latest
    assert not any(current == "Finish" for current, *_ in calls)


def test_suspension_recovery_has_shared_wall_deadline(observation, monkeypatch, clock):
    controller, console = observation
    reads = 0
    def fault(method, args):
        nonlocal reads
        if method == "Read":
            reads += 1
            if reads == 1:
                return batch(error="Script terminated by SQQuerySuspend")
            clock.now += 5
    calls = install_fault(monkeypatch, console, fault)
    with pytest.raises(SegmentationQuerySuspended, match="deadline exhausted"):
        controller.get_scene_perception((640, 360))
    assert reads == 2
    assert calls[-1][2] == pytest.approx(5)
    assert not controller.perception._scene_geometry_cache
    assert controller.perception._latest_segmentation is None


def test_suspension_recovery_does_not_swallow_action_cancellation(observation, monkeypatch, clock):
    controller, console = observation
    reads = 0
    def fault(method, args):
        nonlocal reads
        if method == "Read":
            reads += 1
            clock.now += 0.1
            return batch(error="Script terminated by SQQuerySuspend")
    install_fault(monkeypatch, console, fault)
    with pytest.raises(ExecutionStopped):
        with ExecutionContext(deadline=0.15).activate():
            controller.get_scene_perception((640, 360))
    assert reads == 2
    assert not controller.perception._scene_geometry_cache
    assert controller.perception._latest_segmentation is None


@pytest.mark.parametrize("method,error", [
    ("Begin", "Script terminated by SQQuerySuspend"),
    ("Finish", "Script terminated by SQQuerySuspend"),
    ("Read", "scene registry changed during segmentation"),
])
def test_non_replayable_failures_propagate(observation, monkeypatch, method, error):
    controller, console = observation
    calls = install_fault(monkeypatch, console, lambda current, args:
                          batch(error=error) if current == method else None)
    with pytest.raises(RuntimeError):
        controller.get_scene_perception((640, 360))
    assert sum(current == method for current, *_ in calls) == 1
    assert not controller.perception._scene_geometry_cache
