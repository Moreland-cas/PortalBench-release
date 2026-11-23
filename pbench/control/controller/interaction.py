"""Interaction capabilities bound by GameController; state belongs to the controller."""

from __future__ import annotations


from pbench.control.common.types import ControlResult
from pbench.control.controller.world_queries import held_object_label


def tap_use(self, *, intent: str) -> ControlResult:
    """Send one use-key tap, without aiming or validating its game outcome."""
    verbs = {
        "press_button": "press the centered pedestal button",
        "pick_up": "grab the centered object",
        "drop": "release the held object",
    }
    if intent not in verbs:
        raise ValueError(f"unsupported use intent {intent!r}")
    held = self.get_held_entity()
    if intent in {"press_button", "pick_up"} and held is not None:
        return ControlResult(False, f"{intent} requires empty hands", rejected=True)
    if intent == "drop" and held is None:
        return ControlResult(False, "drop requires a held object", rejected=True)
    self.input_controller.interact()
    self._wait_after_instant_action(self.config)
    return ControlResult(True, f"attempted to {verbs[intent]}")


def jump(self) -> ControlResult:
    """Send one jump input, without aiming or validating its game outcome.

    Jumping preserves the current horizontal speed, so a running jump needs
    forward movement immediately before this tap.
    """
    self.input_controller.jump()
    self._wait_after_instant_action(self.config)
    return ControlResult(True, "attempted to jump")


def fire_portal(self, portal_color: str) -> ControlResult:
    """Fire along the current view without implicit aiming.

    The held-object state is checked first: with something held (a cube or
    a turret) the action is rejected instead of firing. Whether a fired
    shot actually opens a portal is never verified.
    """
    if portal_color not in {"blue", "orange"}:
        raise ValueError("portal_color must be blue or orange")
    held = self.get_held_entity()
    if held is not None:
        _held_ref, held_classname = held
        return ControlResult(
            False,
            f"cannot fire a portal while holding a "
            f"{held_object_label(held_classname)}",
            rejected=True,
        )
    shoot = (self.input_controller.shoot_left if portal_color == "blue"
             else self.input_controller.shoot_right)
    shoot()
    self._wait_after_instant_action(self.config)
    return ControlResult(True, f"attempted to fire {portal_color} portal")
