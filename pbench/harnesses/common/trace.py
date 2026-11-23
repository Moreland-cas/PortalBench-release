"""Request-scoped model audit hooks, including multi-call baseline methods."""
from contextlib import contextmanager
from contextvars import ContextVar

_sink = ContextVar("pbench_model_trace", default=None)


@contextmanager
def record_model_calls(sink):
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def emit_model_trace(event):
    from pbench.live_status import model_event
    model_event(event)
    sink = _sink.get()
    if sink is not None:
        sink(event)
