"""Timed input actions over the shared keyboard/mouse event interface."""

from dataclasses import dataclass
import math
import time

from .sequence import BUTTON_CODES, InputSequence
from pbench.control.common.execution_context import ExecutionContext, ExecutionStopped, current_execution


@dataclass(frozen=True)
class InputSequenceResult:
    ok: bool
    reason: str
    completed_segments: int
    requested_seconds: float
    elapsed_seconds: float
    aborted: bool


class _AbortSequence(Exception):
    pass


class TimedInputExecutor:
    """Execute validated complete-state segments without pausing or observing.

    Cancellation callbacks return an abort reason or None. They must not reset
    the environment while input is held. The caller owns lifecycle recovery.
    ``release_exclusions`` is an optional callable returning keys held by
    persistent input modes (such as crouch); those keys stay held across the
    executor's boundary releases.
    """

    def __init__(self, input_controller, *, monotonic=time.monotonic,
                 sleep=time.sleep, poll_seconds=0.02, release_exclusions=None):
        self.input = getattr(input_controller, "input", input_controller)
        self.monotonic = monotonic
        self.sleep = sleep
        if not math.isfinite(poll_seconds) or poll_seconds <= 0:
            raise ValueError("poll_seconds must be finite and positive")
        self.poll_seconds = poll_seconds
        self._release_exclusions = release_exclusions

    def _release_held(self):
        excluded = (frozenset(self._release_exclusions())
                    if self._release_exclusions is not None else frozenset())
        if excluded:
            self.input.release_all(exclude=excluded)
        else:
            self.input.release_all()

    def configure_release_exclusions(self, exclusions):
        """Point boundary releases at a persistent-input-keys callable."""
        self._release_exclusions = exclusions

    def execute(self, sequence, *, remaining_seconds=None, should_abort=None) -> InputSequenceResult:
        sequence = InputSequence.from_value(sequence)
        if remaining_seconds is not None:
            if (isinstance(remaining_seconds, bool)
                    or not math.isfinite(remaining_seconds) or remaining_seconds < 0):
                raise ValueError("remaining_seconds must be finite and non-negative")
        started = self.monotonic()
        context = current_execution()
        if remaining_seconds is not None or should_abort is not None:
            # Standalone playback is another entry boundary. Internally all
            # checks use the same context policy as benchmark actions.
            parent = context
            limits = [remaining_seconds] if remaining_seconds is not None else []
            if parent is not None and parent.remaining() is not None:
                limits.append(parent.remaining())

            def abort():
                if parent is not None:
                    parent.check()
                return should_abort() if should_abort is not None else None

            context = ExecutionContext(
                deadline=started + min(limits) if limits else None,
                should_abort=abort, clock=self.monotonic,
            )
        keys, buttons = set(), set()
        completed = 0
        reason = "input sequence completed"
        aborted = False

        def check():
            if context is not None:
                context.check()

        try:
            self._release_held()
            deadline = started
            for segment in sequence.segments:
                check()
                # Abort a late schedule instead of compressing short inputs to
                # catch up. Small scheduler jitter is absorbed by the deadline.
                tolerance = min(0.05, segment.seconds * 0.25)
                if self.monotonic() - deadline > tolerance:
                    raise _AbortSequence("input schedule overrun")
                next_keys = set(segment.keys)
                next_buttons = {BUTTON_CODES[b] for b in segment.buttons}
                for key in sorted(keys - next_keys):
                    self.input.key_up(key)
                for button in sorted(buttons - next_buttons):
                    self.input.mouse_up(button)
                for key in sorted(next_keys - keys):
                    self.input.key_down(key)
                for button in sorted(next_buttons - buttons):
                    self.input.mouse_down(button)
                keys, buttons = next_keys, next_buttons
                if segment.mouse_delta != (0, 0):
                    self.input.move_mouse(*segment.mouse_delta)
                if self.monotonic() - deadline > tolerance:
                    raise _AbortSequence("input dispatch overrun")
                deadline += segment.seconds
                while self.monotonic() < deadline:
                    check()
                    delay = min(self.poll_seconds, deadline - self.monotonic(),
                                context.remaining() if context is not None
                                and context.deadline is not None else math.inf)
                    if delay > 0:
                        self.sleep(delay)
                if self.monotonic() - deadline > tolerance:
                    raise _AbortSequence("input schedule overrun")
                completed += 1
        except (_AbortSequence, ExecutionStopped) as exc:
            reason, aborted = str(exc), True
        except Exception as exc:
            reason, aborted = f"input execution failed: {exc}", True
        finally:
            self._release_held()
        return InputSequenceResult(
            not aborted, reason, completed, sequence.requested_seconds,
            self.monotonic() - started, aborted,
        )
