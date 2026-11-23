"""The benchmark action catalog; egocentric at the agent decision boundary."""

from pbench.profile import profile_value
from .schema import (
    AGENT_HOLD_KEYS, HOLD_KEY_COMBOS, ActionSpec, arg_spec, specs_by_name,
    action_parameters_schema,
)

# One execution round may declare at most this many seconds of timed input
# (move_for_duration and wait) across its whole action list.
MAX_ROUND_SECONDS = profile_value("round", "max_round_seconds")

# Keys the agent may hold in one move_for_duration action: WASD singles and forward
# diagonals only. jump owns the space tap and crouch mode owns ctrl, so
# move_for_duration always expresses one coherent body-frame motion.
HOLD_KEYS = AGENT_HOLD_KEYS
HOLD_COMBOS = HOLD_KEY_COMBOS


# Dispatch-level atoms with no controller method of their own.
_DISPATCH_EGOCENTRIC_ACTION_SPECS = (
    ActionSpec(
        "move_for_duration",
        "Hold one body-frame movement direction -- or a diagonal -- "
        "for a duration, then release it. Movement follows the current view.",
        (
            arg_spec("keys", "single keys w/a/s/d; a diagonal (wa, wd, sa, sd) as one combo item or two single items"),
            arg_spec("seconds", "finite non-negative movement seconds"),
        ),
    ),
    ActionSpec(
        "press_button",
        "Requires empty hands. Send one E tap to press whatever pedestal button the view is "
        "centered on. This is only the tap itself, with no walk: use it "
        "when the pedestal is already close and centered. Floor buttons "
        "are weight-activated, never E-pressed.",
    ),
    ActionSpec(
        "pick_up",
        "Requires empty hands. Try to grab the centered object in place with one E tap; no movement or automatic aiming.",
    ),
    ActionSpec(
        "drop",
        "Requires a held object. Send one E tap to release it in place.",
    ),
    ActionSpec(
        "fire_portal",
        "Fire one portal of the requested color along the current view "
        "direction. Rejected when something is held (cube or turret); "
        "drop it before firing.",
        (arg_spec("portal_color", "blue|orange"),),
    ),
    ActionSpec(
        "jump",
        "Send one jump tap.",
    ),
)

# Egocentric inputs, posture and calibrated view control, without scene
# navigation or entity geometry lookup.
EGOCENTRIC_ACTION_SPECS = _DISPATCH_EGOCENTRIC_ACTION_SPECS[:1] + specs_by_name(
    "turn", "level_view", "look_up", "look_down",
) + _DISPATCH_EGOCENTRIC_ACTION_SPECS[1:] + specs_by_name(
    "wait", "crouch", "uncrouch",
)

EGOCENTRIC_ACTION_NAMES = frozenset(spec.name for spec in EGOCENTRIC_ACTION_SPECS)

# Names whose declared seconds count against MAX_ROUND_SECONDS.
_TIMED_ACTION_NAMES = frozenset({"move_for_duration", "wait"})


def declared_round_seconds(actions) -> float:
    """Sum the declared timed seconds of one action round."""
    total = 0.0
    for action in actions:
        if action.name in _TIMED_ACTION_NAMES:
            total += float(action.arguments["seconds"])
    return total


def grounded_specs():
    """Load optional grounded skills when enabled for a run or manual tools."""
    try:
        from pbench.control.grounded_control.specs import GROUNDED_ACTION_SPECS
    except ModuleNotFoundError as exc:
        if exc.name != "pbench.control.grounded_control":
            raise
        return ()
    return GROUNDED_ACTION_SPECS


def get_action_catalog(*, include_grounded: bool = False):
    specs = EGOCENTRIC_ACTION_SPECS + (grounded_specs() if include_grounded else ())
    return tuple({
        "name": spec.name,
        "description": spec.description,
        "arguments": {arg.name: arg.description for arg in spec.arguments},
        "parameters": action_parameters_schema(spec),
    } for spec in specs)
