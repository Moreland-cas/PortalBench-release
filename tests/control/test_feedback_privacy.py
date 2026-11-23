"""Engine identities must not enter model input through skill feedback."""

import json

import pytest

from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from pbench.env.benchmark.boundary import execution_outcome
from pbench.control import Action, ControlResult, EntityRef


def _model_feedback(action, result):
    observation = AgentObservation(
        image=None, agent_step=1, env_step=1, elapsed_seconds=0,
        remaining_seconds=300,
        last_actions=({"action": {"name": action.name,
                                   "arguments": action.arguments},
                       "execution": execution_outcome(action, result)},),
    )
    return json.loads(NativeAgent()._build_user_prompt(observation))[
        "action_feedback"]["last_actions"][0]["execution"]


@pytest.mark.parametrize("classname,noun", [
    ("prop_weighted_cube", "cube"),
    ("prop_monster_box", "cube"),
    ("npc_portal_turret_floor", "turret"),
])
@pytest.mark.parametrize("payload_has_name", [True, False])
def test_grounded_pickup_keeps_engine_names_out_of_model_feedback(
        grounded_controller, monkeypatch, classname, noun, payload_has_name):
    entity = EntityRef("private_target_near_exit", 73)
    payload = {"hit": True, "classname": classname}
    if payload_has_name:
        payload["name"] = "private_payload_opens_exit"
    monkeypatch.setattr(grounded_controller, "_resolve_entity_argument",
                        lambda *a, **kw: entity)
    monkeypatch.setattr(grounded_controller, "get_entity_classname", lambda _: classname)
    monkeypatch.setattr(grounded_controller, "_extract_json", lambda _: payload)
    monkeypatch.setattr(grounded_controller, "get_held_entity", lambda: None)
    monkeypatch.setattr(grounded_controller, "get_center", lambda *a: (100, 20, 30))
    for method in ("move_to", "aim_at", "level_view"):
        monkeypatch.setattr(grounded_controller, method,
                            lambda *a, **kw: ControlResult(True))
    monkeypatch.setattr(grounded_controller, "_wait_after_instant_action", lambda _: None)
    monkeypatch.setattr(grounded_controller.input_controller, "interact",
                        lambda: None, raising=False)

    result = grounded_controller.approach_and_pick_up(bbox_label=1)
    feedback = _model_feedback(Action("approach_and_pick_up", {"obj_frame_id": 1}), result)

    assert feedback == {"status": "completed",
                        "detail": f"attempted to pick up selected {noun}"}


def test_invalid_stair_keeps_engine_name_out_of_model_feedback(
        grounded_controller, monkeypatch):
    monkeypatch.setattr(grounded_controller, "_resolve_entity_argument",
                        lambda *a, **kw: EntityRef("private_exit_door", 74))
    monkeypatch.setattr(grounded_controller, "get_entity_classname", lambda _: "func_door")

    result = grounded_controller.climb_stairs(bbox_label=1)
    feedback = _model_feedback(Action("climb_stairs", {"obj_frame_id": 1}), result)

    assert feedback == {"status": "error",
                        "detail": "selected func_door is not named as a stair"}
