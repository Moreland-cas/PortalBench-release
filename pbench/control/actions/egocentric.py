"""Dispatch egocentric requests to game control and timed input operations."""

from pbench.control.common.types import ControlResult
from pbench.control.timed_input.sequence import InputSequence


def dispatch_egocentric(plan, controller, low_level):
    """Execute one resolved egocentric action and return its control result."""
    if isinstance(plan, ControlResult):
        return plan
    action = plan.action
    args = action.arguments
    name = action.name

    if name == "move_for_duration":
        seconds = float(args["seconds"])
        if seconds <= 0.0:
            return ControlResult(True, "move_for_duration duration is zero")
        sequence = InputSequence.from_value({
            "segments": [{"seconds": seconds,
                          "keys": sorted(set(args["keys"]))}],
        })
        result = low_level.execute(
            sequence)
        return ControlResult(bool(result.ok), result.reason)

    if name in ("press_button", "pick_up", "drop"):
        return controller.tap_use(intent=name)

    if name == "fire_portal":
        return controller.fire_portal(str(args["portal_color"]))

    if name == "jump":
        return controller.jump()

    if name == "turn":
        return controller.turn(str(args["direction"]), float(args["degrees"]))

    if name == "level_view":
        return controller.level_view()

    if name == "look_up":
        return controller.look_up()

    if name == "look_down":
        return controller.look_down()

    if name == "wait":
        return controller.wait(float(args["seconds"]))

    if name == "crouch":
        return controller.crouch()

    if name == "uncrouch":
        return controller.uncrouch()

    raise ValueError(f"unsupported egocentric action {name!r}")
