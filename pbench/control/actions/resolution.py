"""Freeze observation-frame arguments before an execution round starts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from pbench.control.common.types import ControlResult, EntityRef

if TYPE_CHECKING:
    from .models import Action


@dataclass(frozen=True, slots=True)
class ResolvedAction:
    """One action with its observation-frame arguments resolved.

    ``world_target`` replaces ``image_xy`` (a frozen scene ray hit); ``entity`` replaces ``obj_frame_id``.
    Actions without observation-frame arguments carry
    neither and execute from their original arguments.
    """

    action: Action
    world_target: tuple[float, float, float] | None = None
    entity: EntityRef | None = None
    movement_door: EntityRef | None = None

    def rejected(self, reason: str) -> ControlResult:
        return ControlResult(False, reason, rejected=True)


def _grounded_frame_action_names():
    """ID-indexed composites whose obj_frame_id resolves on the decision frame.

    They resolve exactly like ``aim_at_entity``. Absent optional package -> no
    grounded names to resolve. Resolved lazily and cached so a core import
    never loads the optional package.
    """
    try:
        from pbench.control.grounded_control.specs import GROUNDED_ACTION_NAMES
    except ModuleNotFoundError as exc:
        if exc.name != "pbench.control.grounded_control":
            raise
        return frozenset()
    return frozenset(name for name in GROUNDED_ACTION_NAMES if name in {
        "approach_and_pick_up", "approach_and_press_button",
        "step_on_floor_button", "step_on_faith_plate", "place_cube_on_button",
        "climb_stairs", "traverse_door", "enter_funnel",
    })


_grounded_names_cache: frozenset | None = None


def _grounded_frame_names():
    global _grounded_names_cache
    if _grounded_names_cache is None:
        _grounded_names_cache = _grounded_frame_action_names()
    return _grounded_names_cache


def resolve_round(actions, controller):
    """Resolve every observation-frame argument against the decision frame.

    Runs once per execution round while the game is paused, before any
    action executes, so the camera pose and segmentation are exactly the
    ones behind the agent's current observation. Returns a list aligned
    with ``actions``: a :class:`ResolvedAction` for every action that can
    execute, or a rejected :class:`ControlResult` at the first action
    whose arguments cannot be resolved; that action and everything after
    it must not execute.
    """
    grounded_ids = _grounded_frame_names()
    plans = []
    for action in actions:
        try:
            plan = _resolve_one(action, controller, grounded_ids)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            reason = f"resolution against the decision frame failed: {exc}"
            plans.append(ControlResult(False, reason, rejected=True))
            break
        plans.append(plan)
    while len(plans) < len(actions):
        plans.append(
            ControlResult(False, "skipped: an earlier action failed to resolve",
                          rejected=True))
    return plans


def _resolve_one(action, controller, grounded_ids=frozenset()) -> ResolvedAction:
    name = action.name
    args = action.arguments
    if name in ("aim_at_image_point", "fire_portal_at"):
        target = controller.world_point_from_image_point(args["image_xy"])
        return ResolvedAction(action=action, world_target=tuple(target))
    if name == "move_to_image_point":
        target = controller.movement_target_from_image_point(args["image_xy"])
        return ResolvedAction(action=action, world_target=target.point,
                              movement_door=target.door)
    if name == "aim_at_entity":
        entity = controller.resolve_frame_id(args["obj_frame_id"])
        return ResolvedAction(action=action, entity=entity)
    if name in grounded_ids:
        entity = controller.resolve_frame_id(args["obj_frame_id"])
        return ResolvedAction(action=action, entity=entity)
    return ResolvedAction(action=action)
