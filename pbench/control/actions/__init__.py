"""Action contracts and execution, independent of baseline policy."""

from .schema import ActionSpec, ActionArgumentSpec
from .catalog import (
    EGOCENTRIC_ACTION_NAMES, EGOCENTRIC_ACTION_SPECS, MAX_ROUND_SECONDS,
    declared_round_seconds, get_action_catalog,
)
from .resolution import ResolvedAction, resolve_round
from .egocentric import dispatch_egocentric
from .models import Action, validate_json
from .execution import ActionDispatch, ActionExecutor

__all__ = [
    "Action", "ActionSpec", "ActionArgumentSpec", "ActionDispatch", "ActionExecutor",
    "EGOCENTRIC_ACTION_NAMES", "EGOCENTRIC_ACTION_SPECS", "MAX_ROUND_SECONDS",
    "ResolvedAction", "resolve_round", "dispatch_egocentric", "declared_round_seconds",
    "get_action_catalog", "validate_json",
]
