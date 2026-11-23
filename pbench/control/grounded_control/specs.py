"""Action specs owned by the grounded skills.

move_to_image_point and aim_at_entity reuse core controller methods. Other skills live
in this package. Shared spec types come from actions.schema; membership
in the model-facing catalog is explicit.
"""

from __future__ import annotations

from pbench.control.actions.schema import ActionSpec, arg_spec, specs_by_name

# Grounded skills use map points, selected entities, or held-object geometry.
_OWN_GROUNDED_SPECS = (
    ActionSpec(
        "traverse_portal",
        "Approach the requested-color portal from its opening side and walk "
        "through. Already being on that side skips approach; traversal can "
        "fall short.",
        (arg_spec("portal_color", "blue|orange"),),
    ),
    ActionSpec(
        "fire_portal_at",
        "Ray-cast a normalized image point against the decision frame, "
        "aim at its fixed world-space surface hit, then immediately fire "
        "one portal. Fails if no surface is hit or aiming fails. A hit "
        "does not guarantee portal placement. Rejected when something is held.",
        (arg_spec("image_xy", "[normalized_x, normalized_y]"),
         arg_spec("portal_color", "blue|orange")),
    ),
    ActionSpec(
        "approach_and_pick_up",
        "Approach a cube or floor turret and attempt pickup, then level pitch. "
        "Moving targets can be missed. Rejects when another object is held; "
        "succeeds immediately if this target is already held.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "approach_and_press_button",
        "Requires empty hands. Approach and attempt to press the selected pedestal button.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "step_on_floor_button",
        "Move onto the selected player-activatable floor button and settle.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "step_on_faith_plate",
        "Attempt to walk onto the selected faith plate for a fixed-direction launch. "
        "Check the launch in the next observation.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "place_cube_on_button",
        "Place the held cube on the selected button. Rejects if nothing is "
        "held or the held object is not a cube.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "climb_stairs",
        "Approach and climb the selected staircase to its upper landing, "
        "then settle and level pitch.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "traverse_door",
        "Attempt to cross the selected test-chamber door. "
        "Rejects an already-passed door. Every crossing attempt ends the round; "
        "later actions are skipped for a fresh observation.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "enter_funnel",
        "Attempt to enter the selected Excursion Funnel within walking reach. "
        "Walk sideways to leave.",
        (arg_spec("obj_frame_id", "positive integer object label in the current decision frame"),),
    ),
    ActionSpec(
        "drop_turret_from_height",
        "Requires a held floor turret. Look up at the ceiling, drop it, then "
        "level pitch. A kill is not guaranteed; verify in the next observation.",
    ),
)

# Navigation and entity-center alignment are grounded even when implemented by core helpers.
GROUNDED_ACTION_SPECS = specs_by_name("move_to_image_point", "aim_at_entity", "aim_at_image_point") + _OWN_GROUNDED_SPECS

GROUNDED_ACTION_NAMES = frozenset(spec.name for spec in GROUNDED_ACTION_SPECS)
