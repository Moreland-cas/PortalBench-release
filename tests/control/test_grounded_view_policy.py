"""Leveling must preserve target resolution, interaction order, and failure boundaries."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from pbench.control import ControlResult, EntityRef
from pbench.control.common.types import MovementTarget


@pytest.mark.parametrize("action", ["move_to_image_point", "step_on_floor_button",
                                   "approach_and_press_button", "pickup_cube", "pickup_turret"])
@pytest.mark.parametrize("approach_distance", [None, 80.0])
@pytest.mark.parametrize("outcome", ["success", "movement_failed", "initial_level_failed", "post_level_failed"])
def test_level_before_movement_and_after_successful_operation(
        controller, grounded_controller, monkeypatch, action, outcome, approach_distance):
    events = []
    target = (120.0, 40.0, 8.0)
    entity = EntityRef("button", 12)
    cfg = controller.config
    if approach_distance is not None:
        cfg = replace(cfg, interaction_approach_distance_units=approach_distance)
    controller.config = grounded_controller.config = cfg

    def move(point, **kwargs):
        events.append("move")
        assert point == target
        assert kwargs["config"] is cfg
        assert kwargs["stop_on_arrival"] is True
        if action in ("approach_and_press_button", "pickup_cube", "pickup_turret"):
            condition = kwargs["terminal_condition"]
            radius = 112.0 if approach_distance is None else approach_distance
            assert condition.tolerance == radius
            assert condition(SimpleNamespace(origin=(target[0] + radius, target[1], target[2])))
            assert not condition(SimpleNamespace(origin=(target[0] + radius + 1, target[1], target[2])))
        return ControlResult(outcome != "movement_failed", "movement result", 7.0)

    def level(**kwargs):
        events.append("level")
        assert kwargs["config"] is cfg
        failed = (outcome == "initial_level_failed" and events.count("level") == 1
                  or outcome == "post_level_failed" and events.count("level") == 2)
        return ControlResult(not failed, "level result")

    # Patch both explicit composite overrides and core backend dependencies.
    for owner in (controller, grounded_controller):
        monkeypatch.setattr(owner, "move_to", move)
        monkeypatch.setattr(owner, "level_view", level)
    monkeypatch.setattr(controller, "_debug", lambda *a: None)
    monkeypatch.setattr(controller, "_wait_after_instant_action", lambda cfg: None)
    monkeypatch.setattr(grounded_controller, "get_held_entity", lambda: (
        None if action in ("pickup_cube", "pickup_turret", "approach_and_press_button")
        else pytest.fail("leveling must not depend on held-object state")))
    monkeypatch.setattr(grounded_controller, "_resolve_entity_argument", lambda *a, **kw: entity)
    classname = {"approach_and_press_button": "prop_button",
                 "pickup_cube": "prop_weighted_cube",
                 "pickup_turret": "npc_portal_turret_floor"}.get(action, "prop_floor_button")
    monkeypatch.setattr(grounded_controller, "get_entity_classname", lambda _: classname)
    monkeypatch.setattr(grounded_controller, "_extract_json", lambda _: {
        "hit": True, "classname": classname})
    monkeypatch.setattr(grounded_controller, "get_center", lambda *a: target)
    monkeypatch.setattr(grounded_controller, "aim_at", lambda *a, **kw: (
        events.append("aim") or ControlResult(True)))
    monkeypatch.setattr(controller.input_controller, "interact", lambda: events.append("E"), raising=False)

    def ray(_):
        events.append("ray")
        return MovementTarget(target)

    monkeypatch.setattr(controller, "movement_target_from_image_point", ray)
    # Suppress diagnostic pose logging, exercising the real image resolver
    # and the same backend used by frozen-target dispatch.
    navigate = controller.navigate_to_world_target
    monkeypatch.setattr(controller, "navigate_to_world_target", lambda point, **kw:
                        navigate(point, **{**kw, "log_final_pose": False}))
    if action == "move_to_image_point":
        result = controller.move_to_image_point((.2, .8))
        expected = ["ray", "level"]
    else:
        result = getattr(grounded_controller, action)(bbox_label=1)
        expected = ["level"]
    if outcome != "initial_level_failed":
        expected += ["move"]
    if outcome not in ("initial_level_failed", "movement_failed"):
        if action in ("approach_and_press_button", "pickup_cube", "pickup_turret"):
            expected += ["aim", "E"]
        expected += ["level"]
    assert events == expected
    assert result.ok == (outcome == "success")
    assert result.final_distance == (None if outcome == "initial_level_failed" else 7.0)
    if outcome.endswith("level_failed"):
        assert ("initial" if outcome == "initial_level_failed" else "post-") in result.reason
        assert "level_view failed" in result.reason


def test_press_aim_failure_never_interacts_or_levels_after_aim(grounded_controller, monkeypatch):
    core = grounded_controller
    monkeypatch.setattr(core, "get_held_entity", lambda: None)
    monkeypatch.setattr(core, "_resolve_entity_argument", lambda *a, **kw: EntityRef("button", 12))
    monkeypatch.setattr(core, "get_entity_classname", lambda _: "prop_button")
    monkeypatch.setattr(core, "get_center", lambda *a: (100, 20, 30))
    monkeypatch.setattr(core, "move_to", lambda *a, **kw: ControlResult(True, final_distance=9))
    monkeypatch.setattr(core, "aim_at", lambda *a, **kw: ControlResult(False, "aim blocked"))
    monkeypatch.setattr(core.input_controller, "interact", lambda: pytest.fail("must not interact"), raising=False)
    levels = []
    monkeypatch.setattr(core, "level_view", lambda **kw: (
        levels.append("level") or ControlResult(True)))
    result = core.approach_and_press_button(bbox_label=1)
    assert not result.ok and "aim blocked" in result.reason
    assert result.final_distance == 9
    assert levels == ["level"]


def test_image_door_crossing_skips_post_movement_level(controller, monkeypatch):
    door = EntityRef("door", 42)
    monkeypatch.setattr(controller, "movement_target_from_image_point", lambda _: (
        MovementTarget((100, 0, 0), door)))
    crossing = ControlResult(True, "crossed; observe", requires_observation=True)
    monkeypatch.setattr(controller, "traverse_door_target", lambda entity, **kw: (
        crossing if entity == door else pytest.fail("wrong door")))
    monkeypatch.setattr(controller, "level_view", lambda **kw: pytest.fail("observe after crossing"))
    assert controller.move_to_image_point((.5, .5)) is crossing
