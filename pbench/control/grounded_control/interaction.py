"""Extended interaction composites; state belongs to the core controller."""

from __future__ import annotations

from pbench.control.common.execution_context import execution_command

import json
import math
from typing import Any, Mapping
from pbench.control.common.conditions import NearPoint
from pbench.control.common.types import ControlResult, ControlConfig, EntityRef
from pbench.control.controller.movement import estimated_enter_hold_seconds
from pbench.control.controller.world_queries import held_object_label

_CUBE_CLASSNAMES = ("prop_weighted_cube", "prop_monster_box")


def _identity_matches(left: EntityRef, right: EntityRef) -> bool:
    """Return whether two entity identities name the same live entity."""
    if left.targetname is not None and right.targetname is not None:
        return left.targetname == right.targetname
    if left.entity_index is not None and right.entity_index is not None:
        return left.entity_index == right.entity_index
    return False


def _held_pickup_precondition(
    self,
    target: EntityRef,
    *,
    object_noun: str,
) -> ControlResult | None:
    """Gate one pickup composite on the held-object state.

    ``None`` means the hands are empty and the pickup should proceed. A
    result means the composite stops here: holding the selected target
    already is an immediate success, and holding anything else -- another
    cube, another turret, or any other carryable -- is a rejected decision,
    because one E would drop the held object instead.
    """
    held = self.get_held_entity()
    if held is None:
        return None
    held_ref, held_classname = held
    if _identity_matches(target, held_ref):
        return ControlResult(
            True,
            f"the selected {object_noun} is already held",
        )
    held_label = held_object_label(held_classname)
    article = "another" if held_label == object_noun else "a"
    return ControlResult(
        False,
        f"cannot pick up the selected {object_noun} while already holding "
        f"{article} {held_label}",
        rejected=True,
    )

def step_on_floor_button(
    self,
    button_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Level pitch, walk onto a selected floor button, then level pitch again."""
    button = self._resolve_entity_argument(
        button_info,
        bbox_label,
        parameter_name="button_info",
        expected_prop_classes=("prop_floor_button",),
    )
    prop_class = self.get_entity_classname(button)
    if prop_class != "prop_floor_button":
        return ControlResult(
            False,
            "selected entity is not a player-activatable prop_floor_button",
        )
    cfg = config or self.config
    if (
        not math.isfinite(cfg.floor_button_position_tolerance_units)
        or cfg.floor_button_position_tolerance_units < 0.0
    ):
        raise ValueError(
            "floor_button_position_tolerance_units must be finite and non-negative"
        )
    target = self.get_center(button.targetname, button.entity_index)
    if target is None:
        return ControlResult(False, "floor button center is unavailable")
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"step_on_floor_button initial level_view failed: {level_result.reason}",
        )
    result = self.move_to(
        target,
        terminal_condition=NearPoint(
            target, cfg.floor_button_position_tolerance_units,
            xy_only=cfg.walk_xy_only,
        ),
        config=cfg,
        stop_on_arrival=True,
    )
    if not result.ok:
        return ControlResult(
            False,
            f"step_on_floor_button move_to failed: {result.reason}",
            result.final_distance,
        )
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            "step_on_floor_button post-movement level_view failed: "
            f"{level_result.reason}",
            result.final_distance,
        )
    self._wait_after_instant_action(cfg)
    return ControlResult(
        True,
        "attempted to walk onto selected floor button",
        result.final_distance,
    )


# The plate's trigger is treated as a point at its bbox center. The
# approach completes inside a region around that point -- wider than the
# old in-footprint tolerance, so the entry becomes a deliberate face plus
# a timed W hold instead of pressing into the trigger at walk speed. The
# composite's outcome is not the walk's outcome: touching the trigger
# launches the player off the target, so a walk timeout is as consistent
# with a successful launch as with a blocked path, and the composite
# always reports the attempt.
_FAITH_PLATE_APPROACH_REGION_UNITS = 196.0


def step_on_faith_plate(
    self,
    plate_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Walk onto one explicitly selected faith plate to be launched.

    The trigger is treated as a point at the catapult's bbox center. The
    approach walks toward that center and completes inside a region around
    it; the entry then faces the center and holds W for a duration
    estimated from the live distance -- the launch fires on hull contact,
    usually mid-hold. The launch carries the player off the target, so the
    walk's own outcome says nothing about the launch: like a throw or a
    portal shot, the composite reports the attempt and the effect is
    judged from the next observation, never from the controller.
    """
    plate = self._resolve_entity_argument(
        plate_info,
        bbox_label,
        parameter_name="plate_info",
        expected_prop_classes=("trigger_catapult",),
    )
    prop_class = self.get_entity_classname(plate)
    if prop_class != "trigger_catapult":
        return ControlResult(
            False,
            "selected entity is not a faith plate trigger_catapult",
        )
    cfg = config or self.config
    center = self.get_center(plate.targetname, plate.entity_index)
    if center is None:
        return ControlResult(False, "faith plate center is unavailable")
    approach = self.move_to(
        center,
        terminal_condition=NearPoint(
            center,
            _FAITH_PLATE_APPROACH_REGION_UNITS,
            xy_only=cfg.walk_xy_only,
        ),
        config=config,
        stop_on_arrival=False,
    )
    if not approach.ok:
        # A launch mid-walk drags the pose off the target and can end the
        # walk in a timeout; the attempt is still reported and judged from
        # the next observation.
        return ControlResult(
            True,
            "attempted to walk onto selected faith plate",
            approach.final_distance,
        )
    pose = self.read_pose()
    if cfg.walk_xy_only:
        distance = math.hypot(
            center[0] - pose.origin[0],
            center[1] - pose.origin[1],
        )
    else:
        distance = math.dist(center, pose.origin)
    face_result = self.face_point(center, config=cfg)
    if not face_result.ok:
        return ControlResult(
            False,
            f"step_on_faith_plate face_point failed: {face_result.reason}",
            approach.final_distance,
        )
    hold_s = estimated_enter_hold_seconds(
        distance, cfg.faith_plate_enter_hold_constant_s, cfg
    )
    self._hold_movement_key("w", hold_s)
    return ControlResult(
        True,
        "attempted to walk onto selected faith plate",
        approach.final_distance,
    )


def approach_and_press_button(
    self,
    button_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    interaction_approach_distance_units: float | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Level pitch, approach, aim and press empty-handed, then level again."""
    if self.get_held_entity() is not None:
        return ControlResult(False, "press requires empty hands", rejected=True)
    button = self._resolve_entity_argument(
        button_info,
        bbox_label,
        parameter_name="button_info",
        expected_prop_classes=("prop_button",),
    )
    prop_class = self.get_entity_classname(button)
    if prop_class != "prop_button":
        return ControlResult(False, "selected entity is not a prop_button")
    cfg = config or self.config
    if interaction_approach_distance_units is None:
        interaction_approach_distance_units = cfg.interaction_approach_distance_units
    if not math.isfinite(interaction_approach_distance_units) or interaction_approach_distance_units <= 0:
        raise ValueError("interaction_approach_distance_units must be a finite positive number")
    center = self.get_center(button.targetname, button.entity_index)
    if center is None:
        return ControlResult(False, "pedestal button center is unavailable")
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"approach_and_press_button initial level_view failed: {level_result.reason}",
        )
    move_result = self.move_to(
        center,
        terminal_condition=NearPoint(
            center, interaction_approach_distance_units, xy_only=cfg.walk_xy_only
        ),
        config=cfg,
        stop_on_arrival=True,
    )
    if not move_result.ok:
        return ControlResult(
            False,
            f"approach_and_press_button move_to failed: {move_result.reason}",
            move_result.final_distance,
        )
    aim_result = self.aim_at(center, config=cfg)
    if not aim_result.ok:
        return ControlResult(
            False,
            f"approach_and_press_button aim_at failed: {aim_result.reason}",
            move_result.final_distance,
        )
    self.input_controller.interact()
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            "approach_and_press_button post-interaction level_view failed: "
            f"{level_result.reason}",
            move_result.final_distance,
        )
    self._wait_after_instant_action(cfg)
    return ControlResult(
        True,
        "attempted to press selected pedestal button",
        move_result.final_distance,
    )


def approach_and_pick_up(
    self,
    entity_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Approach and aim at a selected cube or floor turret, then try pickup.

    Unlike the egocentric pickup action, this skill moves and aims. The
    frame-local label is resolved once; the type-specific controller then
    refreshes geometry and checks held-object preconditions before moving.
    """
    entity = self._resolve_entity_argument(
        entity_info, bbox_label, parameter_name="entity_info",
        expected_prop_classes=("prop_weighted_cube", "prop_monster_box",
                               "npc_portal_turret_floor"),
    )
    classname = self.get_entity_classname(entity)
    if classname == "npc_portal_turret_floor":
        return self.pickup_turret(entity, config=config)
    if classname in {"prop_weighted_cube", "prop_monster_box"}:
        return self.pickup_cube(entity, config=config)
    return ControlResult(False, "pickup target is not a cube or floor turret",
                         rejected=True)


def pickup_cube(
    self,
    entity_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    interaction_approach_distance_units: float | None = None,
    debug: bool = False,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Move within interaction range and pick up the identified cube.

    The held-object state is checked before any movement: holding the
    selected cube already completes immediately, and holding anything else
    is rejected -- one E would drop the held object instead of grabbing.

    ``entity_info`` identifies the intended entity with
    ``{"targetname": str | None, "entity_index": int | None}``. A
    non-empty target name takes precedence. Before moving, VScript resolves
    that identity again and returns
    the entity's current bbox. This avoids navigating to stale geometry
    when physics has moved a cube since it was observed.

    The current bbox center is passed directly to :meth:`move_to`, using
    ``interaction_approach_distance_units`` as its tolerance (112 units by default).
    After movement succeeds, the center is refreshed before aiming,
    tapping E once, and leveling pitch.

    When ``debug`` is true, the selected bbox center is shown as a small
    green ``DebugDrawBox`` cube for 20 seconds.
    """
    entity = self._resolve_entity_argument(
        entity_info,
        bbox_label,
        parameter_name="entity_info",
        expected_prop_classes=("prop_weighted_cube", "prop_monster_box"),
    )
    targetname = entity.targetname
    entity_index = entity.entity_index
    cfg = config or self.config
    if interaction_approach_distance_units is None:
        interaction_approach_distance_units = cfg.interaction_approach_distance_units
    if (
        not math.isfinite(interaction_approach_distance_units)
        or interaction_approach_distance_units <= 0.0
    ):
        raise ValueError("interaction_approach_distance_units must be a finite positive number")

    output = execution_command(self.console,
        "script printl(PBench.ApiControl.PickupCubeEntityJson("
        f"{json.dumps(targetname)},{json.dumps(entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return ControlResult(
            False,
            "pickup target could not be resolved: "
            + str(payload.get("reason", "unknown reason")),
        )
    if payload.get("classname") not in (
        "prop_weighted_cube",
        "prop_monster_box",
    ):
        return ControlResult(False, "pickup target was not a cube or monster box")

    precondition = _held_pickup_precondition(
        self,
        EntityRef(targetname=targetname, entity_index=entity_index),
        object_noun="cube",
    )
    if precondition is not None:
        return precondition

    cube_center = self.get_center(targetname, entity_index)
    if cube_center is None:
        return ControlResult(False, "pickup cube center is unavailable")

    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"pickup_cube initial level_view failed: {level_result.reason}",
        )

    self._debug(
        "pickup_cube: "
        f"targetname={targetname!r}, entity_index={entity_index}, "
        f"center={cube_center}, "
        f"move_tolerance={interaction_approach_distance_units:g}"
    )
    if debug:
        center_x, center_y, center_z = cube_center
        execution_command(self.console,
            "script "
            "DebugDrawBox("
            f"Vector({center_x:.17g},{center_y:.17g},{center_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),0,255,0,255,20.0)",
            timeout=1.0,
        )
        self._debug("pickup_cube: drew debug box (green=bbox center)")

    move_result = self.move_to(
        cube_center,
        terminal_condition=NearPoint(
            cube_center, interaction_approach_distance_units, xy_only=cfg.walk_xy_only
        ),
        config=cfg,
        stop_on_arrival=True,
    )
    self._debug(
        f"pickup_cube: move result={move_result}"
    )
    if not move_result.ok:
        return ControlResult(
            False,
            f"pickup_cube move_to failed: {move_result.reason}",
            move_result.final_distance,
        )

    cube_center = self.get_center(targetname, entity_index)
    if cube_center is None:
        return ControlResult(False, "pickup cube center is unavailable after approach")
    aim_result = self.aim_at(cube_center, config=cfg)
    if not aim_result.ok:
        return ControlResult(
            False,
            f"pickup_cube aim failed: {aim_result.reason}",
            move_result.final_distance,
        )

    self.input_controller.interact()
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"pickup_cube post-interaction level_view failed: {level_result.reason}",
            move_result.final_distance,
        )

    self._wait_after_instant_action(cfg)
    return ControlResult(
        True,
        "attempted to pick up selected cube",
        move_result.final_distance,
    )


def pickup_turret(
    self,
    entity_info: EntityRef | Mapping[str, Any] | None = None,
    *,
    bbox_label: int | None = None,
    debug: bool = False,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Walk to an identified floor turret and pick it up.

    The held-object state is checked before any movement: holding the
    selected turret already completes immediately, and holding anything
    else is rejected -- one E would drop the held object instead.

    ``entity_info`` identifies the intended turret with
    ``{"targetname": str | None, "entity_index": int | None}``. A non-empty
    target name takes precedence. Like :meth:`approach_and_press_button`, the
    turret's current bbox center is passed directly to :meth:`move_to` with
    ``interaction_approach_distance_units``, and only after movement succeeds does the
    controller aim at that center and tap E once. The aim uses the center
    refreshed after the approach walk. The grab is never verified.

    When ``debug`` is true, the selected bbox center is shown as a small
    green ``DebugDrawBox`` cube for 20 seconds.
    """
    entity = self._resolve_entity_argument(
        entity_info,
        bbox_label,
        parameter_name="entity_info",
        expected_prop_classes=("npc_portal_turret_floor",),
    )
    targetname = entity.targetname
    entity_index = entity.entity_index
    cfg = config or self.config
    if (
        not math.isfinite(cfg.interaction_approach_distance_units)
        or cfg.interaction_approach_distance_units <= 0.0
    ):
        raise ValueError(
            "interaction_approach_distance_units must be finite and positive"
        )

    output = execution_command(self.console,
        "script printl(PBench.ApiControl.PickupTurretEntityJson("
        f"{json.dumps(targetname)},{json.dumps(entity_index)}))",
        timeout=1.0,
    )
    payload = self._extract_json(output)
    if not payload.get("hit"):
        return ControlResult(
            False,
            "pickup target could not be resolved: "
            + str(payload.get("reason", "unknown reason")),
        )
    if payload.get("classname") != "npc_portal_turret_floor":
        return ControlResult(False, "pickup target was not a floor turret")

    precondition = _held_pickup_precondition(
        self,
        EntityRef(targetname=targetname, entity_index=entity_index),
        object_noun="turret",
    )
    if precondition is not None:
        return precondition

    turret_center = self.get_center(targetname, entity_index)
    if turret_center is None:
        return ControlResult(False, "pickup turret center is unavailable")

    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"pickup_turret initial level_view failed: {level_result.reason}",
        )

    self._debug(
        "pickup_turret: "
        f"targetname={targetname!r}, entity_index={entity_index}, "
        f"center={turret_center}, "
        f"move_tolerance={cfg.interaction_approach_distance_units:g}"
    )
    if debug:
        center_x, center_y, center_z = turret_center
        execution_command(self.console,
            "script "
            "DebugDrawBox("
            f"Vector({center_x:.17g},{center_y:.17g},{center_z:.17g}),"
            "Vector(-2,-2,-2),Vector(2,2,2),0,255,0,255,20.0)",
            timeout=1.0,
        )
        self._debug("pickup_turret: drew debug box (green=bbox center)")

    move_result = self.move_to(
        turret_center,
        terminal_condition=NearPoint(
            turret_center, cfg.interaction_approach_distance_units, xy_only=cfg.walk_xy_only
        ),
        config=cfg,
        stop_on_arrival=True,
    )
    self._debug(
        f"pickup_turret: move result={move_result}"
    )
    if not move_result.ok:
        return ControlResult(
            False,
            f"pickup_turret move_to failed: {move_result.reason}",
            move_result.final_distance,
        )

    turret_center = self.get_center(targetname, entity_index)
    if turret_center is None:
        return ControlResult(False, "pickup turret center is unavailable after approach")
    aim_result = self.aim_at(turret_center, config=cfg)
    if not aim_result.ok:
        return ControlResult(
            False,
            f"pickup_turret aim failed: {aim_result.reason}",
            move_result.final_distance,
        )

    self.input_controller.interact()
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            "pickup_turret post-interaction level_view failed: "
            f"{level_result.reason}",
            move_result.final_distance,
        )

    self._wait_after_instant_action(cfg)
    return ControlResult(
        True,
        "attempted to pick up selected turret",
        move_result.final_distance,
    )


def drop_turret_from_height(
    self,
    *,
    config: ControlConfig | None = None,
) -> ControlResult:
    """Drop the turret already held by the player from height.

    This convenience action deliberately performs no turret lookup or
    pickup. It first checks the held-object state: nothing held, or a
    non-turret held, is rejected before any input. It then looks up at the
    ceiling, sends one E to release the held turret, and levels pitch
    again; the fall does the killing. Like every composite the kill itself
    is never verified here -- judge it from the next observation.
    """
    cfg = config or self.config
    held = self.get_held_entity()
    if held is None:
        return ControlResult(
            False,
            "no turret is held to drop from height",
            rejected=True,
        )
    _held_ref, held_classname = held
    if held_classname != "npc_portal_turret_floor":
        return ControlResult(
            False,
            f"a {held_object_label(held_classname)} is held, not a turret",
            rejected=True,
        )
    look_result = self.look_up(config=cfg)
    if not look_result.ok:
        return ControlResult(
            False,
            f"drop_turret_from_height look_up failed: {look_result.reason}",
        )
    self.input_controller.interact()
    self._debug("drop_turret_from_height: sent E to drop the held turret")
    self._wait_after_instant_action(cfg)
    level_result = self.level_view(config=cfg)
    if not level_result.ok:
        return ControlResult(
            False,
            f"drop_turret_from_height level_view failed: {level_result.reason}",
        )
    return ControlResult(True, "attempted to drop picked turret from height")
