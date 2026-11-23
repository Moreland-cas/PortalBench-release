"""Validated action dispatch over shared game and input controllers."""

from __future__ import annotations

import math
import time
from typing import Mapping, Any
from pbench.control.common.execution_context import ExecutionContext, ExecutionStopped
from pbench.control.common.types import ControlResult
from pbench.control.timed_input.executor import TimedInputExecutor
from .catalog import EGOCENTRIC_ACTION_NAMES
from .models import Action
from .resolution import ResolvedAction
from .egocentric import dispatch_egocentric


class ActionDispatch:
    """Dispatch egocentric actions and grounded conveniences to the controllers."""

    def __init__(self, controller, low_level=None):
        self.controller = controller
        self._low_level = low_level
        if low_level is not None:
            # An injected executor must honor persistent input modes the
            # same way the lazily built one does.
            configure = getattr(low_level, "configure_release_exclusions", None)
            if configure is not None:
                configure(getattr(controller, "persistent_input_keys", None))

    @property
    def low_level(self):
        # Built lazily so controller-only fakes and tests never need a
        # working input backend unless timed input is actually dispatched.
        if self._low_level is None:
            self._low_level = TimedInputExecutor(
                self.controller.input_controller,
                release_exclusions=getattr(
                    self.controller, "persistent_input_keys", None),
            )
        return self._low_level

    def execute(
        self,
        value: Mapping[str, Any] | Action,
        *,
        remaining_seconds: float | None = None,
        should_abort=None,
        resolved: ResolvedAction | None = None,
    ) -> ControlResult:
        try:
            action = Action.from_value(value)
            # The dispatch layer re-checks against the full submittable set:
            # model decisions were already restricted to the egocentric catalog
            # (plus the grounded-control arm's composites) by
            # decision_schema/ActionBatch; manual tooling shares the check.
            Action.validate(action, allow_grounded=True)
            if remaining_seconds is not None:
                if isinstance(remaining_seconds, bool) or not math.isfinite(remaining_seconds):
                    raise ValueError("remaining_seconds must be finite")
                remaining_seconds = max(0.0, float(remaining_seconds))
                if remaining_seconds <= 0.0:
                    return ControlResult(False, "experiment time budget exhausted",
                                         rejected=True)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            return ControlResult(False, f"invalid action: {exc}", rejected=True)

        context = ExecutionContext(
            deadline=None if remaining_seconds is None else time.monotonic() + remaining_seconds,
            should_abort=should_abort,
        )
        try:
            with context.activate():
                if action.name in EGOCENTRIC_ACTION_NAMES:
                    plan = resolved if resolved is not None else ResolvedAction(action)
                    low_level = self.low_level if action.name == "move_for_duration" else None
                    return dispatch_egocentric(plan, self.controller, low_level)
                from pbench.control.grounded_control import dispatch_grounded
                return dispatch_grounded(action, self.controller, resolved=resolved)
        except ExecutionStopped as exc:
            return ControlResult(False, str(exc))
        except (KeyError, TypeError, ValueError, RuntimeError, TimeoutError, ConnectionError) as exc:
            return ControlResult(False, f"action execution failed: {exc}")


class ActionExecutor:
    """Authorize and dispatch the unified action interface over a shared input layer."""

    def __init__(self, controller, low_level=None):
        self.controller = controller
        self.dispatch = ActionDispatch(controller, low_level)

    @property
    def low_level(self):
        return self.dispatch.low_level

    def validate(self, value):
        if isinstance(value, Action):
            action = Action(value.name, dict(value.arguments))
        else:
            action = Action.from_value(value)
        # Manual sessions and replay may submit grounded skills; model
        # decisions are restricted to the configured catalog upstream.
        action.validate(allow_grounded=True)
        return action

    def release_inputs(self):
        release = getattr(self.controller, "release_inputs", None)
        if release is not None:
            release()

    def release_all_inputs(self):
        """Hard lifecycle release: also clears persistent input modes."""
        release = getattr(self.controller, "release_all_inputs", None)
        if release is not None:
            release()
            return
        release = getattr(self.controller, "release_inputs", None)
        if release is not None:
            try:
                release(force=True)
            except TypeError:
                release()

    def execute(self, value, *, remaining_seconds=None, should_abort=None,
                resolved=None):
        return self.dispatch.execute(
            value,
            remaining_seconds=remaining_seconds,
            should_abort=should_abort,
            resolved=resolved,
        )
