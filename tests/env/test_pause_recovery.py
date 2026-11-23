"""An ambiguous pause acknowledgement must never yield a live observation."""
from types import SimpleNamespace

import pytest

from pbench.env.runtime import PortalRuntime, _PAUSE_TIME_MARKER


def make_runtime(handler):
    runtime = PortalRuntime.__new__(PortalRuntime)
    runtime.use_speedhack = False
    clock = SimpleNamespace(now=0.0)
    calls = []
    def command(text, timeout=5.0):
        calls.append((text, timeout))
        return handler(text, timeout, clock)
    runtime._pconsole = SimpleNamespace(command=command)
    runtime._monotonic = lambda: clock.now
    runtime._sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
    return runtime, clock, calls


@pytest.mark.parametrize("already_paused", [True, False])
def test_pause_timeout_confirms_before_replay(already_paused):
    pauses = 0
    def handler(text, timeout, clock):
        nonlocal pauses
        if text == "setpause":
            pauses += 1
            if pauses == 1:
                clock.now += timeout
                raise TimeoutError("ambiguous acknowledgement")
            return ""
        return _PAUSE_TIME_MARKER + str(10 if already_paused else clock.now)
    runtime, clock, calls = make_runtime(handler)
    runtime.setpause()
    assert pauses == (1 if already_paused else 2)
    assert calls[1][0].startswith("script printl")
    assert calls[2][0].startswith("script printl")
    assert clock.now == pytest.approx(5.15)


def test_last_timed_out_replay_is_still_confirmed():
    pauses = 0
    def handler(text, timeout, clock):
        nonlocal pauses
        if text == "setpause":
            pauses += 1
            clock.now += timeout
            raise TimeoutError("lost acknowledgement")
        return _PAUSE_TIME_MARKER + str(42 if pauses == 3 else clock.now)
    runtime, clock, calls = make_runtime(handler)
    runtime.setpause()
    assert pauses == 3
    assert clock.now < 10


@pytest.mark.parametrize("advance_clock", [True, False])
def test_permanent_pause_timeouts_are_bounded(advance_clock):
    def handler(text, timeout, clock):
        if advance_clock:
            clock.now += timeout
        raise TimeoutError("stalled")
    runtime, clock, calls = make_runtime(handler)
    with pytest.raises(TimeoutError, match="could not confirm paused state"):
        runtime.setpause()
    assert len(calls) <= 6
    assert sum(text == "setpause" for text, _ in calls) <= 3
    assert clock.now <= 10


@pytest.mark.parametrize("payload", ["no marker", _PAUSE_TIME_MARKER + "nan",
                                      _PAUSE_TIME_MARKER + "bad",
                                      (_PAUSE_TIME_MARKER + "1\n") * 2])
def test_invalid_pause_confirmation_is_not_retried(payload):
    def handler(text, timeout, clock):
        if text == "setpause":
            raise TimeoutError("lost acknowledgement")
        return payload
    runtime, _, calls = make_runtime(handler)
    with pytest.raises(RuntimeError, match="invalid game time"):
        runtime.setpause()
    assert len(calls) == 2


@pytest.mark.parametrize("during_recovery", [False, True])
def test_closed_transport_propagates_immediately(during_recovery):
    def handler(text, timeout, clock):
        if during_recovery and text == "setpause":
            raise TimeoutError("lost acknowledgement")
        raise ConnectionError("closed")
    runtime, _, calls = make_runtime(handler)
    with pytest.raises(ConnectionError):
        runtime.setpause()
    assert len(calls) == (2 if during_recovery else 1)
