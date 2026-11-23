"""Environment action submissions, independent of model message formats."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping
from pbench.control.actions import (
    Action, ActionDispatch, ActionExecutor, EGOCENTRIC_ACTION_SPECS,
    MAX_ROUND_SECONDS, declared_round_seconds, get_action_catalog, validate_json,
)

MAX_ACTIONS_PER_DECISION = 5


@dataclass(frozen=True, slots=True)
class ActionBatch:
    """A bounded list of actions submitted in one environment interaction."""

    actions: tuple[Action, ...]

    @classmethod
    def from_value(cls, value):
        if isinstance(value, cls):
            return value
        if isinstance(value, Action):
            return cls((Action.from_value(value),))
        if isinstance(value, Mapping) and "actions" in value:
            value = value["actions"]
        elif isinstance(value, Mapping):
            value = [value["action"]] if "action" in value else [value]
        if not isinstance(value, (list, tuple)) or not value:
            raise ValueError("action batch must contain a non-empty actions list")
        return cls(tuple(Action.from_value(item) for item in value))

    def validate(self, *, max_actions=MAX_ACTIONS_PER_DECISION,
                 allow_grounded=False):
        if not self.actions:
            raise ValueError("action batch must contain a non-empty actions list")
        if len(self.actions) > max_actions:
            raise ValueError(f"action batch exceeds max_actions={max_actions}")
        for action in self.actions:
            action.validate(allow_grounded=allow_grounded)
        return self


def action_list_schema(*, max_actions=MAX_ACTIONS_PER_DECISION, include_grounded=False):
    """JSON form of the environment submission, without model-only fields."""
    from pbench.control.actions.catalog import grounded_specs
    from pbench.control.actions.schema import action_parameters_schema
    specs = EGOCENTRIC_ACTION_SPECS + (grounded_specs() if include_grounded else ())
    return {"type": "array", "minItems": 1, "maxItems": max_actions,
            "items": {"oneOf": [
                {"type": "object", "additionalProperties": False,
                 "description": spec.description,
                 "required": ["name", "arguments"], "properties": {
                     "name": {"const": spec.name},
                     "arguments": action_parameters_schema(spec)}}
                for spec in specs]}}
