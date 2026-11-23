"""Action metadata and JSON Schema construction.

Catalog membership is explicit and independent of controller method discovery.
"""

from __future__ import annotations

from dataclasses import dataclass
from pbench.control.timed_input.sequence import (
    ALLOWED_KEYS, BUTTON_CODES, MAX_MOUSE_DELTA, MAX_SEGMENTS, MAX_SEQUENCE_SECONDS,
)


@dataclass(frozen=True, slots=True)
class ActionArgumentSpec:
    """One JSON-compatible argument exposed to optional agents."""

    name: str
    description: str
    required: bool = True


@dataclass(frozen=True, slots=True)
class ActionSpec:
    """One action contract; catalog membership is independent of implementation."""

    name: str
    description: str
    arguments: tuple[ActionArgumentSpec, ...] = ()

def arg_spec(name: str, description: str, *, required: bool = True) -> ActionArgumentSpec:
    """Shared constructor helper for the spec tables in this package."""
    return ActionArgumentSpec(name, description, required=required)


CORE_ACTION_SPECS = (
    ActionSpec("crouch", "Hold crouch until explicitly released."),
    ActionSpec("uncrouch", "Release persistent crouch mode."),
    ActionSpec(
        "level_view",
        "Return the view pitch to horizontal.",
    ),
    ActionSpec(
        "look_up",
        "Raise the view to maximum upward pitch, facing the ceiling.",
    ),
    ActionSpec(
        "look_down",
        "Lower the view to maximum downward pitch, facing the floor.",
    ),
    ActionSpec("face_point", "Face a world-space point horizontally."),
    ActionSpec(
        "aim_at_entity",
        "Aim the view at the current geometric center of an object selected "
        "in the latest frame, converging with both axes from the current "
        "state; pitch is not leveled.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "turn",
        "Turn left/right (yaw) or up/down (pitch) by a relative number of "
        "degrees (0 to 180), using approximate alignment; the other axis is preserved.",
        (arg_spec("direction", "left|right|up|down"), arg_spec("degrees", "number")),
    ),
    ActionSpec(
        "aim_at_image_point",
        "Select a scene surface using normalized image coordinates. Ray-cast "
        "against the decision frame and track that fixed world-space hit "
        "while moving. Fails if no surface is hit; no world coordinates "
        "are accepted.",
        (arg_spec("image_xy", "[normalized_x, normalized_y]"),),
    ),
    ActionSpec(
        "wait",
        "Let the game advance without sending input for the requested wall-clock duration.",
        (arg_spec("seconds", "finite non-negative seconds"),),
    ),
    ActionSpec(
        "move_to_image_point",
        "Turn in place toward the selected surface hit, then walk straight toward it "
        "and settle. The target is not projected to a walkable floor; arrival uses "
        "horizontal distance only. No path planning, obstacle avoidance or hazard "
        "detection. Rays stop at glass, grates, portal surfaces, light bridges and "
        "doors, including open doors. A door hit uses traverse_door and ends the round.",
        (arg_spec("image_xy", "[normalized_x, normalized_y]"),),
    )
)

CORE_ACTIONS_BY_NAME = {spec.name: spec for spec in CORE_ACTION_SPECS}
CORE_ACTION_NAMES = frozenset(CORE_ACTIONS_BY_NAME)

# Keys the egocentric move_for_duration action may hold. Only WASD: jump owns the space tap,
# crouch mode owns ctrl, and E is owned by the single-tap use atoms.
AGENT_HOLD_KEYS = frozenset({"w", "a", "s", "d"})

# The exact key combinations move_for_duration accepts: single directions and forward
# diagonals only, so move_for_duration always expresses one coherent body-frame motion.
HOLD_KEY_COMBOS = frozenset(frozenset(combo) for combo in (
    ("w",), ("a",), ("s",), ("d",),
    ("w", "a"), ("w", "d"), ("s", "a"), ("s", "d"),
))

# A diagonal may also arrive spelled as one combo item ("wd"), matching how
# the catalog prose names the diagonals; validation expands it to single keys.
HOLD_COMBO_STRINGS = {"wa": ("w", "a"), "wd": ("w", "d"),
                      "sa": ("s", "a"), "sd": ("s", "d")}


def expand_hold_keys(value):
    """Expand accepted key spellings into a frozenset of single keys."""
    keys = set()
    for item in value or ():
        keys.update(HOLD_COMBO_STRINGS.get(item, (item,)))
    return frozenset(keys)


def get_core_action_spec(name: str) -> ActionSpec:
    """Return one public action spec or raise ``KeyError`` for an unknown name."""
    return CORE_ACTIONS_BY_NAME[name]


def specs_by_name(*names: str) -> tuple[ActionSpec, ...]:
    """Select controller-method specs by name, preserving the given order."""
    return tuple(get_core_action_spec(name) for name in names)


def action_parameters_schema(spec: ActionSpec) -> dict:
    """JSON Schema shared by model prompts, validation, and manual controls."""
    number = {"type": "number", "minimum": 0}
    properties = {}
    for arg in spec.arguments:
        name = arg.name
        schema = dict(number)
        if name == "direction":
            schema = {"type": "string", "enum": (
                ["left", "right", "up", "down"] if spec.name == "turn" else ["left", "right"]
            )}
            if not arg.required:
                schema["default"] = "right"
        elif name == "portal_color":
            schema = {"type": "string", "enum": ["blue", "orange"]}
        elif name == "obj_frame_id":
            schema = {"type": "integer", "minimum": 1}
        elif name == "keys":
            schema = {"type": "array", "uniqueItems": True,
                      "items": {"type": "string",
                                "enum": sorted(AGENT_HOLD_KEYS) + sorted(HOLD_COMBO_STRINGS)},
                      "description": "Items are single keys from w/a/s/d; a"
                                     " diagonal may be one combo item"
                                     " (wa, wd, sa, sd) or two single items,"
                                     " e.g. ['w', 'd'] for forward-right."}
        elif name in {"image_xy", "point"}:
            size = 2 if name == "image_xy" else 3
            schema = {"type": "array", "minItems": size, "maxItems": size,
                      "items": ({"type": "number", "minimum": 0, "maximum": 1}
                                if size == 2 else {"type": "number"})}
        elif name == "degrees":
            schema["maximum"] = 180
        elif name == "tolerance":
            schema.update(default=48, description="Source world units; target-region radius.")
        elif name == "search_radius":
            schema.update(default=1024, description="Source world units; engine nearest search, not visibility limited.")
        elif name == "timeout_s":
            schema.update(default=8, description="Controller wall-clock timeout in seconds.")
        elif name in {"seconds", "duration_s"}:
            schema["description"] = "Wall-clock seconds at normal game speed; capped by remaining budget."
        elif name == "segments":
            schema = {"type": "array", "minItems": 1, "maxItems": MAX_SEGMENTS,
                      "description": f"Total duration must not exceed {MAX_SEQUENCE_SECONDS} seconds.",
                      "items": {"type": "object", "additionalProperties": False,
                                "required": ["seconds"], "properties": {
                "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": MAX_SEQUENCE_SECONDS},
                "keys": {"type": "array", "uniqueItems": True,
                         "items": {"type": "string", "enum": sorted(ALLOWED_KEYS)}},
                "buttons": {"type": "array", "uniqueItems": True,
                            "items": {"type": "string", "enum": list(BUTTON_CODES)}},
                "mouse_delta": {"type": "array", "minItems": 2, "maxItems": 2,
                                "items": {"type": "integer", "minimum": -MAX_MOUSE_DELTA,
                                          "maximum": MAX_MOUSE_DELTA}},
            }}}
        schema.setdefault("description", arg.description)
        properties[name] = schema
    return {"type": "object", "properties": properties,
            "required": [arg.name for arg in spec.arguments if arg.required],
            "additionalProperties": False}
