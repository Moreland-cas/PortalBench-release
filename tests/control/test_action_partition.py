"""Behavioral contracts for the egocentric/grounded experiment boundary."""

from types import SimpleNamespace

import pytest

from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt
from pbench.control import Action, ActionExecutor, ControlResult, EntityRef
from pbench.control.controller.interaction import tap_use


@pytest.mark.parametrize("name", [
    "hold", "press", "pickup", "enter_crouch_mode", "exit_crouch_mode",
    "face_center", "shoot_portal_at_image_point", "approach_and_pickup",
    "press_pedestal_button", "enter_beam", "aim_at", "move_to",
    "go_through_portal", "go_through_door", "level_pitch",
])
def test_v82_rejects_retired_action_names(name):
    with pytest.raises(ValueError, match="unsupported action"):
        Action(name, {}).validate(allow_grounded=True)
    prompt = build_agent_system_prompt(grounded_control=True)
    assert f"- {name} " not in prompt
    assert f'"name":"{name}"' not in prompt


@pytest.mark.parametrize("intent,holding,allowed", [
    ("press_button", False, True), ("press_button", True, False),
    ("pick_up", False, True), ("pick_up", True, False),
    ("drop", False, False), ("drop", True, True),
])
def test_use_intents_guard_before_any_input(intent, holding, allowed):
    events = []
    controller = SimpleNamespace(
        config=object(),
        get_held_entity=lambda: (
            (EntityRef("cube", 7), "prop_weighted_cube") if holding else None),
        input_controller=SimpleNamespace(interact=lambda: events.append("e")),
        _wait_after_instant_action=lambda _: events.append("wait"),
    )
    result = tap_use(controller, intent=intent)
    assert result.ok == allowed
    assert result.rejected == (not allowed)
    assert events == (["e", "wait"] if allowed else [])


@pytest.mark.parametrize("name,args", [
    ("aim_at_image_point", {"image_xy": [0.5, 0.5]}),
    ("move_to_image_point", {"image_xy": [0.5, 0.5]}),
    ("aim_at_entity", {"obj_frame_id": 1}),
    ("approach_and_pick_up", {"obj_frame_id": 1}),
])
def test_grounded_targets_require_explicit_catalog_opt_in(name, args):
    with pytest.raises(ValueError, match="unsupported action"):
        Action(name, args).validate()
    Action(name, args).validate(allow_grounded=True)


def test_prompts_match_experimental_boundary():
    base = build_agent_system_prompt()
    full = build_agent_system_prompt(grounded_control=True)
    assert "Egocentric basic actions" in base
    assert "tracks the frozen world hit" in full
    assert "- aim_at_image_point " not in base
    assert '"name":"aim_at_image_point"' not in base
    assert "- aim_at_image_point " in full
    assert "- move_to_image_point " not in base
    assert "- aim_at_entity " not in base
    assert "World-point actions take" not in full
    assert "- move_to_image_point " in full and "- aim_at_entity " in full
    pickup_entry = next(line for line in full.splitlines() if line.startswith("- pick_up "))
    assert "centered object in place with one E tap" in pickup_entry
    assert "no movement or automatic aiming" in pickup_entry
    for removed in ("throw", "move_towards_for_duration", "pickup_cube",
                    "pickup_turret", "kill_picked_turret"):
        assert f"- {removed} " not in full
    schema = decision_schema(include_grounded=True)
    choices = schema["properties"]["actions"]["items"]["oneOf"]
    assert len(choices) == 27
    assert all("point" not in item["properties"]["arguments"]["properties"]
               for item in choices)


@pytest.mark.parametrize("classname,method", [
    ("prop_weighted_cube", "pickup_cube"),
    ("prop_monster_box", "pickup_cube"),
    ("npc_portal_turret_floor", "pickup_turret"),
])
def test_unified_pickup_resolves_label_and_delegates_selected_identity(
    grounded_controller, monkeypatch, classname, method,
):
    selected = EntityRef(entity_index=42)
    calls = []
    grounded_controller.controller.perception._latest_segmentation = {
        "snapshot_id": "selected-frame",
        "objects": [{"bbox_label": 5, "entity_info": {
            "targetname": "selected-object", "entity_index": 42,
            "prop_class": classname,
        }}],
    }
    grounded_controller.bind_visible_object_ids("selected-frame", {"object_5": 5})
    monkeypatch.setattr(grounded_controller, "get_entity_classname", lambda _: classname)
    monkeypatch.setattr(grounded_controller, method,
                        lambda entity, **_: calls.append(entity) or ControlResult(True, "attempted"))
    result = ActionExecutor(grounded_controller).execute(
        Action("approach_and_pick_up", {"obj_frame_id": 5}))
    assert result.ok
    assert calls == [selected]


def test_grounded_press_rejects_holding_before_approach(grounded_controller, monkeypatch):
    monkeypatch.setattr(grounded_controller, "get_held_entity",
                        lambda: (EntityRef("cube", 7), "prop_weighted_cube"))
    monkeypatch.setattr(grounded_controller, "resolve_bbox_label",
                        lambda *a, **k: pytest.fail("must reject before target lookup or movement"))
    result = grounded_controller.approach_and_press_button(bbox_label=1)
    assert result.rejected and not result.ok
