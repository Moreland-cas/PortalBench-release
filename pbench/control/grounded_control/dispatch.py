"""Dispatch the explicitly enabled grounded action catalog."""
from __future__ import annotations

from .controller import GroundedController


def dispatch_grounded(action, controller, *, resolved=None):
    """Execute optional skills over an explicit extension or a core controller.

    ``resolved`` is the decision-frame resolution for observation-frame
    arguments (a frozen world target or entity); when present it replaces
    runtime re-resolution so an earlier action of the same round cannot
    change what a later composite points at.
    """

    from pbench.control.controller.game import GameController
    if isinstance(controller, GameController):
        controller = GroundedController(controller)

    args = action.arguments
    name = action.name

    if name == "aim_at_image_point":
        if resolved is not None and resolved.world_target is not None:
            return controller.aim_at(resolved.world_target)
        return controller.aim_at_image_point(args["image_xy"])

    if name == "aim_at_entity":
        if resolved is not None and resolved.entity is not None:
            return controller.aim_at_entity(resolved.entity)
        return controller.aim_at_entity(controller.resolve_frame_id(args["obj_frame_id"]))

    if name == "move_to_image_point":
        if resolved is not None and resolved.movement_door is not None:
            return controller.traverse_door_target(
                resolved.movement_door, timeout_s=controller.config.move_approach_timeout_s)
        if resolved is None or resolved.world_target is None:
            # Direct callers resolve against the current view. Benchmark
            # rounds resolve their targets before any action executes.
            # The stop distance and timeout are controller-owned constants;
            # the agent picks only the image point.
            return controller.move_to_image_point(
                args["image_xy"],
                tolerance=48.0,
                timeout_s=controller.config.move_approach_timeout_s,
            )
        return controller.navigate_to_world_target(
            resolved.world_target,
            tolerance=48.0,
            timeout_s=controller.config.move_approach_timeout_s,
        )

    if name == "traverse_portal":
        return controller.traverse_portal(str(args["portal_color"]))
    if name == "fire_portal_at":
        kwargs = {}
        if resolved is not None and resolved.world_target is not None:
            # The surface hit was frozen on the decision frame; aim there so
            # an earlier action of the same round cannot change what this
            # shot points at.
            kwargs["world_target"] = resolved.world_target
        return controller.fire_portal_at(
            args["image_xy"], str(args["portal_color"]), **kwargs)
    if name == "drop_turret_from_height":
        return controller.drop_turret_from_height()

    selected_object_actions = {
        "approach_and_pick_up": ("approach_and_pick_up", "entity_info"),
        "approach_and_press_button": ("approach_and_press_button", "button_info"),
        "step_on_floor_button": ("step_on_floor_button", "button_info"),
        "step_on_faith_plate": ("step_on_faith_plate", "plate_info"),
        "place_cube_on_button": ("place_cube_on_button", "button_info"),
        "climb_stairs": ("climb_stairs", "stair_info"),
        "traverse_door": ("traverse_door", "door_info"),
        "enter_funnel": ("enter_funnel", "beam_info"),
    }
    if name in selected_object_actions:
        method, parameter_name = selected_object_actions[name]
        kwargs = {}
        if name == "traverse_door":
            kwargs.update(timeout_s=controller.config.move_approach_timeout_s)
        if resolved is not None and resolved.entity is not None:
            # The frame-local ID was frozen to an entity on the decision frame; pass
            # the entity so composites skip their own label lookup.
            kwargs[parameter_name] = resolved.entity
        else:
            kwargs[parameter_name] = controller.resolve_frame_id(args["obj_frame_id"])
        return getattr(controller, method)(**kwargs)

    raise ValueError(f"unsupported grounded action {name!r}")
