"""Validated action requests shared by agents and manual tooling."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping
from .catalog import EGOCENTRIC_ACTION_SPECS
from .schema import HOLD_KEY_COMBOS, action_parameters_schema, expand_hold_keys

_EGOCENTRIC_SPEC_BY_NAME = {spec.name: spec for spec in EGOCENTRIC_ACTION_SPECS}


@dataclass(frozen=True, slots=True)
class Action:
    """One validated request to the public action interface."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_value(cls, value: Mapping[str, Any] | Action) -> Action:
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("action must be an object")
        if set(value) - {"name", "arguments"}:
            raise ValueError("unsupported action fields")
        name = value.get("name")
        arguments = value.get("arguments", {})
        if not isinstance(name, str) or not name.strip():
            raise ValueError("action name must be a non-empty string")
        if not isinstance(arguments, Mapping):
            raise TypeError("action arguments must be an object")
        arguments = dict(arguments)
        return cls(name=name.strip(), arguments=arguments)

    def validate(self, *, allow_grounded: bool = False) -> None:
        """Check the action against the catalog (egocentric by default).

        ``allow_grounded`` admits the implemented conveniences of
        ``pbench.control.grounded_control`` for manual sessions, replay, and
        model decisions in grounded-control runs.
        """
        if self.name in _EGOCENTRIC_SPEC_BY_NAME:
            spec = _EGOCENTRIC_SPEC_BY_NAME[self.name]
        elif allow_grounded:
            from .catalog import grounded_specs
            specs = {spec.name: spec for spec in grounded_specs()}
            if self.name not in specs:
                raise ValueError(f"unsupported action {self.name!r}")
            spec = specs[self.name]
        else:
            raise ValueError(f"unsupported action {self.name!r}")
        allowed = frozenset(argument.name for argument in spec.arguments)
        provided = frozenset(self.arguments)
        unknown = provided - allowed
        if unknown:
            raise ValueError(
                f"unsupported arguments for {self.name}: {sorted(unknown)!r}"
            )
        missing = frozenset(
            argument.name for argument in spec.arguments if argument.required
        ) - provided
        if missing:
            raise ValueError(
                f"missing arguments for {self.name}: {sorted(missing)!r}"
            )
        validate_json(self.arguments, action_parameters_schema(spec))
        if self.name == "move_for_duration":
            keys = expand_hold_keys(self.arguments.get("keys"))
            if keys not in HOLD_KEY_COMBOS:
                raise ValueError(
                    "move_for_duration keys must be one of w, a, s, d, wa, wd, sa, sd"
                )
            # Canonicalize to single keys so dispatch, replay, and run logs
            # never see combo spellings.
            self.arguments["keys"] = sorted(keys)


def validate_json(value, schema):
    from jsonschema import Draft202012Validator
    # JSON Schema numbers alone also accept Python NaN/Infinity.
    try:
        import json
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("action must contain finite JSON values") from exc
    error = next(Draft202012Validator(schema).iter_errors(value), None)
    if error is not None:
        path = ".".join(str(part) for part in error.absolute_path)
        raise ValueError(f"invalid action {path}: {error.message}")
