"""One scoped deadline and cancellation policy for an entire action.

ContextVar keeps synchronous composite calls on the same budget without adding
budget arguments to every skill. Direct controller calls have no active context.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math
import time
from typing import Callable


class ExecutionStopped(RuntimeError):
    """An action must stop; cleanup still runs through ordinary finally blocks."""


_active: ContextVar[ExecutionContext | None] = ContextVar("control_execution", default=None)
_checking: ContextVar[bool] = ContextVar("control_execution_checking", default=False)


@dataclass(frozen=True)
class ExecutionContext:
    deadline: float | None = None
    should_abort: Callable[[], str | None] | None = None
    clock: Callable[[], float] = lambda: time.monotonic()

    def __post_init__(self):
        if self.deadline is not None and not math.isfinite(self.deadline):
            raise ValueError("execution deadline must be finite")

    def remaining(self) -> float | None:
        return None if self.deadline is None else max(0.0, self.deadline - self.clock())

    def check(self) -> None:
        if self.deadline is not None and self.clock() >= self.deadline:
            raise ExecutionStopped("action time budget exhausted")
        # Cancellation may itself query the engine. Avoid recursive polling.
        if self.should_abort is not None and not _checking.get():
            token = _checking.set(True)
            try:
                reason = self.should_abort()
            finally:
                _checking.reset(token)
            if reason:
                raise ExecutionStopped(str(reason))
            if self.deadline is not None and self.clock() >= self.deadline:
                raise ExecutionStopped("action time budget exhausted")

    @contextmanager
    def activate(self):
        token = _active.set(self)
        try:
            self.check()
            yield self
            self.check()
        finally:
            _active.reset(token)


def current_execution() -> ExecutionContext | None:
    return _active.get()


def check_execution() -> None:
    context = _active.get()
    if context is not None:
        context.check()


def execution_sleep(seconds: float) -> None:
    context = _active.get()
    if context is None:
        time.sleep(seconds)
        return
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("sleep duration must be finite and non-negative")
    end = time.monotonic() + seconds
    while True:
        context.check()
        remaining = end - time.monotonic()
        if remaining <= 0:
            return
        budget = context.remaining()
        time.sleep(min(0.02, remaining, budget if budget is not None else math.inf))


def execution_command(console, *args, **kwargs):
    context = _active.get()
    if context is None:
        return console.command(*args, **kwargs)
    context.check()
    remaining = context.remaining()
    if remaining is not None:
        timeout = kwargs.get("timeout")
        kwargs["timeout"] = remaining if timeout is None else min(timeout, remaining)
    result = console.command(*args, **kwargs)
    context.check()
    return result
