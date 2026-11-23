from __future__ import annotations

import json
import numpy as np
import pytest

from types import SimpleNamespace

from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.control.actions import validate_json
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from pbench.harnesses.common.trace import record_model_calls
from pbench.harnesses.pbench_baseline_harness.prompts import (
    DEFAULT_GOAL, GAME_INTRODUCTION, GAME_ELEMENTS, GAME_MOTION_REFERENCE,
    build_observation_protocol, decision_protocol_text,
)
from pbench.control import ControlResult


class FakeLlm:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class FakeController:
    def __init__(self):
        self.calls = []

    def turn(self, direction, degrees):
        self.calls.append(("turn", direction, degrees))
        return ControlResult(True, "turned")


class FakeEnv:
    def __init__(self):
        self.controller = FakeController()
        self.pause_count = 0
        self.resume_count = 0

    def create_game_controller(self):
        return self.controller

    def capture_rgb(self):
        return np.zeros((8, 12, 3), dtype=np.uint8)

    def setpause(self):
        self.pause_count += 1

    def resume(self):
        self.resume_count += 1

    def is_complete(self):
        return bool(self.controller.calls)


def observation(image, **overrides):
    values = {
        "image": image,
        "agent_step": 0,
        "env_step": 0,
        "elapsed_seconds": 0.0,
        "remaining_seconds": 600.0,
    }
    values.update(overrides)
    return AgentObservation(**values)


def test_native_prompt_composes_protocol_once_and_uses_current_catalog():
    agent = NativeAgent()
    prompt = agent.system_prompt
    from pbench.env.benchmark.actions import MAX_ACTIONS_PER_DECISION
    decision_text = decision_protocol_text(MAX_ACTIONS_PER_DECISION)
    for module in (GAME_INTRODUCTION, GAME_ELEMENTS, GAME_MOTION_REFERENCE,
                   build_observation_protocol(), decision_text):
        assert prompt.count(module) == 1
    assert prompt.count(DEFAULT_GOAL) == 1
    assert prompt.count("## Action catalog") == 1
    assert prompt.count("## Observations") == 1
    assert '"$schema"' not in prompt
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    catalog = prompt.split("## Action catalog\n", 1)[1].split("\n## ", 1)[0]
    names = [line[2:].split(" ", 1)[0] for line in catalog.splitlines() if line.startswith("- ")]
    assert names == [item["properties"]["name"]["const"] for item in
                     decision_schema()["properties"]["actions"]["items"]["oneOf"]]
    user_prompt = agent._build_user_prompt(observation(None))
    assert "task" not in json.loads(user_prompt)
    assert DEFAULT_GOAL not in user_prompt


def test_prompt_assembles_from_observation_flags():
    from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    budget = MemoryBudget(enabled=True, max_chars=1000, max_images=3)
    full = build_agent_system_prompt(
        memory_budget=budget,
        policy=PromptPolicy(perception=True, geometry_3d=True,
                            layout_3d=True, event_feedback=True,
                            execution_feedback=True, stable_object_ids=True,
                            solution_plan=True))
    minimal = build_agent_system_prompt(
        memory_budget=budget,
        policy=PromptPolicy(perception=False,
                            geometry_3d=False, layout_3d=False,
                            event_feedback=False,
                            execution_feedback=False, stable_object_ids=False,
                            solution_plan=False))

    # Skeleton modules always render in both arms.
    for prompt in (full, minimal):
        assert "## Observations" in prompt
        assert "- action_feedback:" in prompt
        assert "## Decisions" in prompt
        assert "## Action catalog" in prompt
        assert "### Run lifecycle" in prompt
        assert GAME_ELEMENTS in prompt

    # Channel bullets and sub-features appear exactly when enabled.
    assert "- perception:" in full and "- perception:" not in minimal
    assert "- obj_global_id:" in full and "- obj_global_id:" not in minimal
    assert "- event_feedback:" in full and "- event_feedback:" not in minimal
    assert "- solution_plan:" in full and "- solution_plan:" not in minimal
    assert "bbox_3d" in full and "bbox_3d" not in minimal
    assert "camera_pose" in full and "camera_pose" not in minimal
    assert "Source world coordinates" in full
    assert "Source world coordinates" not in minimal

    # Execution feedback clause and judgment-source list follow the flags.
    assert "execution with status and detail" in full
    assert "execution with status and detail" not in minimal
    assert "No execution status or detail is reported" in minimal
    assert "from event_feedback, perception, and the images, never from status or detail" in full
    assert "Judge what actually happened from the images." in minimal
    assert "never from status or detail" not in minimal

    # No "only while enabled" hedges remain anywhere.
    for hedge in ("only while geometry_3d is enabled", "while enabled",
                  "when execution feedback is enabled", "when enabled"):
        assert hedge not in full, hedge
        assert hedge not in minimal, hedge

    # The context-field ordering lists only enabled groups.
    full_flat = " ".join(full.split())
    assert ("run context (solution_plan), global layout (layout_3d; refreshed each observation), "
            "your carried memory, current-state data (action_feedback, perception, event_feedback)") in full_flat
    assert "current-state data (action_feedback)" in " ".join(minimal.split())

    # World-coordinate caveats only when coordinates exist.
    assert "Remembered coordinates may be stale" in full
    assert "Remembered coordinates may be stale" not in minimal

    # Extended control without perception warns about unusable labels.
    ext_no_sem = build_agent_system_prompt(
        grounded_control=True,
        policy=PromptPolicy(perception=False,
                            geometry_3d=False, layout_3d=False, event_feedback=False,
                            execution_feedback=True, stable_object_ids=False,
                            solution_plan=False))
    assert "## Grounded controller behavior" in ext_no_sem
    assert "This run supplies no visible obj_frame_id" in ext_no_sem


@pytest.mark.parametrize("max_actions", [1, 2, 3, 5])
def test_prompt_examples_are_legal_under_the_runs_action_schema(max_actions):
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    from pbench.harnesses.pbench_baseline_harness.prompts import build_action_examples

    examples = build_action_examples(max_actions)
    assert "perception" not in examples
    lists = [json.loads(line.strip()) for line in examples.splitlines()
             if line.strip().startswith("[{")]
    assert lists
    for actions in lists:
        validate_json({"observation": "example", "reasoning": "example",
                       "actions": actions}, decision_schema(max_actions=max_actions))


@pytest.mark.parametrize("flags, message", [
    ({"layout_3d": True}, "layout_3d requires stable_object_ids"),
    ({"solution_plan": True}, "plan requires layout_3d"),
])
def test_prompt_entry_points_reject_unavailable_channel_dependencies(flags, message):
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    policy = PromptPolicy(**flags)
    for build in (build_observation_protocol, decision_protocol_text,
                  build_agent_system_prompt):
        with pytest.raises(ValueError, match=message):
            build(policy=policy)


def test_event_advice_is_global_anonymous_and_respects_disabled_channels():
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy

    policy = PromptPolicy(perception=False,
                          event_feedback=False, execution_feedback=False)
    prompt = NativeAgent(prompt_policy=policy, grounded_control=True).system_prompt
    assert "Judge what actually happened from the images" in prompt
    assert "action_feedback.last_actions execution feedback" not in prompt
    assert "event feedback, or" not in prompt
    assert "reported in action_feedback.last_actions with status skipped" not in prompt
    assert "This run supplies no visible obj_frame_id" in prompt
    anonymous = build_observation_protocol(PromptPolicy())
    assert "Events are anonymous" in anonymous
    assert "Grounded events carry" not in anonymous
    stable = build_observation_protocol(PromptPolicy(stable_object_ids=True))
    assert "Events are anonymous" in stable
    assert "global allowlisted event deltas" in stable
    assert "Grounded events carry" not in stable
    assert "shared by perception and grounded events" not in stable
    assert "Event feedback has no instance identity" in stable


def test_prompt_structure_and_output_contract_across_legal_flag_combinations():
    from itertools import product
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    fields = ("perception", "geometry_3d", "layout_3d",
              "stable_object_ids", "solution_plan", "event_feedback", "execution_feedback")
    checked = 0
    for values in product((False, True), repeat=len(fields)):
        flags = dict(zip(fields, values))
        if not flags["perception"] and any(
            flags[name] for name in ("geometry_3d", "layout_3d",
                                    "stable_object_ids", "solution_plan")
        ):
            continue
        if flags["layout_3d"] and not flags["stable_object_ids"]:
            continue
        if flags["solution_plan"] and not flags["layout_3d"]:
            continue
        for memory_enabled, extended, cap in product((False, True), (False, True), (1, 5)):
            prompt = build_agent_system_prompt(
                policy=PromptPolicy(**flags),
                memory_budget=MemoryBudget(enabled=memory_enabled),
                grounded_control=extended, max_actions=cap,
                budget_seconds=300, max_model_calls=300)
            headings = [line for line in prompt.splitlines() if line.startswith("#")]
            assert len(headings) == len(set(headings))
            expected = ["# Task", "# Interaction protocol",
                        "## Run rules", "### Run budget", "### Run lifecycle",
                        "## Observations"]
            expected.extend(["## Decisions", "## Targeting and movement"])
            if memory_enabled:
                expected.append("## Memory protocol")
            expected.append("## Action catalog")
            if extended:
                expected.append("## Grounded controller behavior")
            expected.extend(["# Game mechanics", "# Spatial and motion reference", "## Action examples"])
            expected.append("# Response format")
            assert [heading for heading in headings if heading in expected] == expected
            assert ("## Memory protocol" in headings) == memory_enabled
            assert ("## Grounded controller behavior" in headings) == extended
            assert ("Also return `memory`" in prompt) == memory_enabled
            assert ("Memory-referenced frames" in prompt) == memory_enabled
            for flag, marker in (("perception", "- perception:"),
                                 ("layout_3d", "- layout_3d:"),
                                 ("stable_object_ids", "- obj_global_id:"),
                                 ("solution_plan", "- solution_plan:"),
                                 ("event_feedback", "- event_feedback:"),
                                 ("execution_feedback", "execution with status and detail")):
                assert (marker in prompt) == flags[flag]
            # Shared definitions must remain available for both local 3D and
            # layout-only policies, without disclosing disabled self-state.
            has_geometry = flags["geometry_3d"] or flags["layout_3d"]
            assert ("- Shared 3D geometry:" in prompt) == has_geometry
            assert prompt.count("Corners are center +/- a +/- b +/- c") == int(has_geometry)
            assert ("camera_pose is compact T_c2w" in prompt) == flags["geometry_3d"]
            for placeholder in ("memory_rule", "label_targets", "frame_freeze", "frame_rules",
                                "coord_note", "speed_estimates", "max_actions", "max_round_seconds",
                                "skipped_feedback", "timed_composites", "extended_intro",
                                "context_fields", "image_order", "budget_seconds", "max_model_calls",
                                "decision_example"):
                assert "{" + placeholder + "}" not in prompt
            # The output example remains parseable JSON with the real envelope.
            decision = next(json.loads(line) for line in prompt.splitlines()
                            if line.startswith('{"observation":'))
            assert len(decision["actions"]) == (min(2, cap) if extended else 1)
            assert ("memory" in decision) == memory_enabled
            validate_json(decision, decision_schema(max_actions=cap, include_grounded=extended))
            checked += 1
    assert checked == 288


@pytest.mark.parametrize("cap", [1, 2, 5])
def test_native_prompt_describes_action_lists_and_feedback_boundaries(cap):
    agent = NativeAgent(max_actions_per_decision=cap)
    prompt = agent.system_prompt
    procedure = prompt.split("# Decision procedure\n", 1)[1]
    # The envelope and batching rules have one definition, in Decisions;
    # the procedure retains goal selection, inspection and failure recovery.
    assert f"1-{cap} items in `actions`" in prompt
    assert "always an array even for one action" in prompt
    assert "using the full cap is optional" in prompt
    assert "Combine actions determined from current evidence" in prompt
    assert "why the sequence follows and where feedback is needed" in prompt
    assert "advance the goal or resolve uncertainty" in procedure
    assert "reassess the target, preconditions, or viewpoint before repeating" in procedure
    assert "Stop the list before a step whose choice or target requires a new observation" in prompt
    assert "Body-relative inputs such as move_for_duration and turn use the orientation at their execution time" in prompt
    example = next(json.loads(line) for line in prompt.splitlines()
                   if line.startswith('{"observation":'))
    batch, error = agent._parse_decision(example)
    assert error == ""
    assert [action.name for action in batch.actions] == [
        action["name"] for action in example["actions"]]


def test_extended_catalog_documents_optional_intent_and_marks_composites():
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    from pbench.harnesses.pbench_baseline_harness.prompts import build_action_prompt

    catalog = build_action_prompt(include_grounded=True)
    assert "- throw " not in catalog
    lines = {line[2:].split(" ", 1)[0]: line
             for line in catalog.splitlines() if line.startswith("- ")}
    for action in decision_schema(include_grounded=True)["properties"]["actions"]["items"]["oneOf"]:
        name = action["properties"]["name"]["const"]
        assert ("[grounded]" in lines[name]) == (name in {
            "aim_at_image_point", "move_to_image_point", "aim_at_entity", "traverse_portal", "fire_portal_at",
            "approach_and_pick_up", "approach_and_press_button", "step_on_floor_button",
            "step_on_faith_plate", "place_cube_on_button", "climb_stairs", "traverse_door",
            "enter_funnel", "drop_turret_from_height"})


def test_grounded_control_arm_admits_composite_catalog():
    agent = NativeAgent(grounded_control=True)
    prompt = agent.system_prompt
    assert "## Grounded controller behavior" in prompt
    assert "There are no world-coordinate actions" not in prompt
    from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
    names = [item["properties"]["name"]["const"] for item in decision_schema(
        include_grounded=True)["properties"]["actions"]["items"]["oneOf"]]
    catalog = prompt.split("## Action catalog\n", 1)[1].split("\n## ", 1)[0]
    catalog_names = [line[2:].split(" ", 1)[0]
                     for line in catalog.splitlines() if line.startswith("- ")]
    assert catalog_names == names
    # The v48 trimmed set plus the re-admitted portal-shot composite,
    # nothing containing "nearest" and none of the v47 removals.
    expected = {
        "move_to_image_point", "aim_at_entity", "traverse_portal",
        "fire_portal_at", "approach_and_pick_up", "approach_and_press_button", "step_on_floor_button",
        "place_cube_on_button", "drop_turret_from_height",
    }
    assert expected <= set(names)
    assert not any("nearest" in name for name in names)
    for removed in ("move_forward", "go_through_nearest_portal",
                    "drop_cube", "execute_input_sequence"):
        assert removed not in names

    # The extended schema accepts a composite decision; the default one
    # rejects the same decision.
    decision = {"observation": "", "reasoning": "",
                "actions": [{"name": "approach_and_pick_up",
                             "arguments": {"obj_frame_id": 1}}]}
    validate_json(decision, decision_schema(include_grounded=True))
    with pytest.raises(ValueError):
        validate_json(decision, decision_schema())

    batch = ActionBatch.from_value(decision)
    batch.validate(allow_grounded=True)
    with pytest.raises(ValueError):
        batch.validate()

    # A v47-only action is rejected in both modes.
    with pytest.raises(ValueError):
        ActionBatch.from_value({"actions": [
            {"name": "move_forward", "arguments": {"seconds": 1.0}}]}
        ).validate(allow_grounded=True)

    # A batch built through the agent parses only under the extended flag.
    image = np.zeros((4, 4, 3), dtype=np.uint8)
    extended_agent = NativeAgent(
        grounded_control=True,
        llm_callable=lambda **_: decision,
        api_key="test",
    )
    parsed = extended_agent(observation(image))
    assert parsed is not None and parsed.actions[0].name == "approach_and_pick_up"
    atomic_agent = NativeAgent(
        llm_callable=lambda **_: decision,
        api_key="test",
    )
    assert atomic_agent(observation(image)) is None


def test_compact_catalog_preserves_parameter_constraints():
    from pbench.harnesses.pbench_baseline_harness.prompts import build_action_prompt

    catalog_text = build_action_prompt(include_grounded=True)
    assert 'direction: "left"|"right"|"up"|"down"' in catalog_text
    assert "degrees: number (>=0, <=180)" in catalog_text
    assert "obj_frame_id: integer" in catalog_text
    assert "image_xy: array<number (>=0, <=1)> (length>=2, length<=2)" in catalog_text
    for hidden in ("timeout_s", "tolerance?:", "search_radius", "default="):
        assert hidden not in catalog_text
    for name in ("fire_portal", "move_for_duration", "jump", "move_to_image_point"):
        assert f"- {name} " in catalog_text
    assert "level_view {}:" in catalog_text
    assert "- pickup_nearest_cube " not in catalog_text
    assert "- execute_input_sequence " not in catalog_text


@pytest.mark.parametrize("action,clauses", [
    ("move_to_image_point", (
        "selected surface hit", "not projected to a walkable floor",
        "horizontal distance only", "settle", "No path planning",
        "including open doors", "A door hit uses traverse_door and ends the round")),
    ("approach_and_pick_up", (
        "cube or floor turret", "Moving targets can be missed",
        "Rejects when another object is held", "succeeds immediately if this target is already held")),
    ("approach_and_press_button", ("Requires empty hands", "pedestal button")),
    ("step_on_floor_button", ("player-activatable floor button", "settle")),
    ("step_on_faith_plate", ("fixed-direction launch", "Check the launch in the next observation")),
    ("place_cube_on_button", ("held cube", "held object is not a cube")),
    ("climb_stairs", ("upper landing", "settle and level pitch")),
    ("traverse_door", ("already-passed door", "Every crossing attempt ends the round",
        "later actions are skipped", "fresh observation")),
    ("enter_funnel", ("within walking reach", "Walk sideways to leave")),
    ("traverse_portal", ("opening side", "Already being on that side skips approach", "traversal can fall short")),
    ("drop_turret_from_height", ("Requires a held floor turret", "ceiling", "level pitch", "kill is not guaranteed")),
])
def test_catalog_documents_agent_facing_skill_limits(action, clauses):
    from pbench.harnesses.pbench_baseline_harness.prompts import build_action_prompt

    catalog = build_action_prompt(include_grounded=True)
    entry = next(line for line in catalog.splitlines() if line.startswith(f"- {action} "))
    for clause in clauses:
        assert clause in entry


def test_deduplicated_prompt_preserves_shared_failures_and_surface_hit_requirement():
    prompt = NativeAgent(grounded_control=True).system_prompt
    # The compact catalog and shared rules describe the public contract.
    # Phase ordering, geometry refresh and cleanup branches are exercised by
    # control tests, rather than required as duplicated prose per action.
    for clause in (
        "ID-indexed composites bind to the decision-frame entity. Moving targets can be missed",
        "Interaction composites send one E tap",
        "Ordinary image-point navigation, pickup, pedestal pressing, floor-button approach and stair climbing level pitch before moving and after successful completion",
        "Pickup, pedestal pressing and floor-button approach settle before interaction or completion",
        "Failed actions may leave the view tilted",
        "In-place E actions do not move or aim",
        "not necessarily their intended game effect",
    ):
        assert clause in prompt
    # Agent rounds resolve a scene hit before dispatch; the old open-sky
    # description contradicted that contract and must not return.
    entry = next(line for line in prompt.splitlines() if line.startswith("- fire_portal_at "))
    assert "Fails if no surface is hit or aiming fails" in entry
    assert "A hit does not guarantee portal placement" in entry
    assert "even an open-sky ray sends the shot" not in prompt


def test_custom_goal_is_present_only_in_system_prompt():
    goal = "Reach the marked exit after activating the laser receiver."
    agent = NativeAgent(global_goal=goal)
    assert agent.system_prompt.count(goal) == 1
    assert DEFAULT_GOAL not in agent.system_prompt
    assert goal not in agent._build_user_prompt(observation(None))


def test_native_agent_uses_one_model_call_and_controller_feedback():
    llm = FakeLlm(
        [
            {
                "observation": "The right side is unexplored.",
                "reasoning": "Turn right to inspect it.",
                "actions": [{
                    "name": "turn",
                    "arguments": {"direction": "right", "degrees": 20},
                }],
            },
            {
                "observation": "A corridor is now visible.",
                "reasoning": "Inspect the corridor.",
                "actions": [{
                    "name": "turn",
                    "arguments": {"direction": "left", "degrees": 10},
                }],
            },
        ]
    )
    agent = NativeAgent(
        llm_callable=llm,
        api_key="test-key",
        base_url="https://example.invalid/v1",
        proxy_url="socks5://127.0.0.1:1080",
        timeout_s=30.0,
        reasoning_effort="medium",
    )
    obs = np.zeros((8, 12, 3), dtype=np.uint8)

    action = agent(observation(obs))

    assert list(action.actions) == [Action(
        "turn",
        {"direction": "right", "degrees": 20},
    )]
    assert len(llm.calls) == 1
    assert len(llm.calls[0]["user_images"]) == 1
    assert llm.calls[0]["user_image_refs"] == [
        {"life_id": 0, "env_step": 0}]
    assert llm.calls[0]["api_key"] == "test-key"
    assert llm.calls[0]["base_url"] == "https://example.invalid/v1"
    assert llm.calls[0]["proxy_url"] == "socks5://127.0.0.1:1080"
    assert llm.calls[0]["timeout_s"] == 30.0
    assert llm.calls[0]["reasoning_effort"] == "medium"

    action = agent(
        observation(
            obs,
            agent_step=1,
            env_step=1,
            last_actions=[{
                "action": {"name": action.actions[0].name,
                           "arguments": action.actions[0].arguments},
                "execution": {"status": "completed", "detail": "turned"},
            }],
            memory={"text": "spawn faces a closed door",
                    "images": [{"life_id": 0, "env_step": 0, "note": "spawn"}]},
            console_delta="controller console feedback",
            seen_objects=("cube-1",),
            predicate_history=(
                {"event_type": "predicate", "predicate_name": "IsHeld"},
            ),
        )
    )

    assert list(action.actions) == [Action(
        "turn",
        {"direction": "left", "degrees": 10},
    )]
    prompt = llm.calls[1]["user_prompt"]
    assert "turned" in prompt
    assert "spawn faces a closed door" in prompt
    assert "controller console feedback" not in prompt
    assert "cube-1" not in prompt
    assert "IsHeld" not in prompt


def test_native_agent_receives_segmentation_in_prompt():
    llm = FakeLlm(
        [{
            "observation": "A cube is visible.",
            "reasoning": "Face frame object 1.",
            "actions": [{
                "name": "aim_at_entity",
                "arguments": {"obj_frame_id": 1},
            }],
        }]
    )
    agent = NativeAgent(llm_callable=llm, grounded_control=True)
    segmentation = {
        "snapshot_id": "obs-1",
        "image_size": [12, 8],
        "objects": [{
            "obj_global_id": "object_1",
            "entity_info": {
                "targetname": "cube-1",
                "entity_index": 42,
                "prop_class": "prop_weighted_cube",
                "semantic_class": "weighted_cube",
            },
            "bbox_2d": [0.1, 0.2, 0.4, 0.5],
            "bbox_3d": {"center": [1, 2, 3],
                        "half_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
            # Visualization-only wireframe geometry must not reach the model.
            "bbox_3d_segments": [[[0.1, 0.2], [0.4, 0.5]]],
            "segments": [],
        }],
    }

    action = agent(
        observation(
            np.zeros((8, 12, 3), dtype=np.uint8),
            segmentation=segmentation,
        )
    )

    assert list(action.actions) == [Action(
        "aim_at_entity", {"obj_frame_id": 1}
    )]
    assert '"obj_global_id":"object_1"' in llm.calls[0]["user_prompt"]
    assert "bbox_label" not in llm.calls[0]["user_prompt"]
    assert '"targetname":"cube-1"' in llm.calls[0]["user_prompt"]
    assert '"bbox_2d":[0.1,0.2,0.4,0.5]' in llm.calls[0]["user_prompt"]
    assert '"bbox_3d":{"center":[1,2,3]' in llm.calls[0]["user_prompt"]
    assert "bbox_3d_segments" not in llm.calls[0]["user_prompt"]


def test_native_agent_rejects_action_outside_public_catalog():
    llm = FakeLlm(
        [
            {
                "observation": "A corridor is visible.",
                "reasoning": "Use a low-level movement.",
                    "action": {"name": "move_left", "arguments": {}},
            }
        ]
    )
    agent = NativeAgent(llm_callable=llm)

    action = agent(observation(np.zeros((8, 12, 3), dtype=np.uint8)))

    assert action is None
    assert "unsupported action" in agent.last_decision_error


def test_native_agent_does_not_accept_model_reported_completion():
    llm = FakeLlm(
        [
            {
                "observation": "The model thinks the task is complete.",
                "reasoning": "Stop.",
                "actions": [None],
                "finish": True,
            }
        ]
    )
    agent = NativeAgent(llm_callable=llm)

    action = agent(observation(np.zeros((8, 12, 3), dtype=np.uint8)))

    assert action is None
    assert agent.last_decision_error


def test_native_agent_is_a_single_observation_to_action_callable():
    llm = FakeLlm(
        [
            {
                "observation": "Inspect the right side.",
                "reasoning": "Turn right.",
                "actions": [{
                    "name": "turn",
                    "arguments": {"direction": "right", "degrees": 15},
                }],
            },
        ]
    )
    agent = NativeAgent(llm_callable=llm)
    action = agent(observation(np.zeros((8, 12, 3), dtype=np.uint8)))

    assert list(action.actions) == [Action("turn", {"direction": "right", "degrees": 15})]
    assert len(llm.calls) == 1


def test_configured_action_cap_shapes_prompt_and_parsing():
    agent = NativeAgent(max_actions_per_decision=5)
    assert "1-5 items" in agent.system_prompt
    assert "Actions execute in list order" in agent.system_prompt
    five = {"observation": "", "reasoning": "", "actions": [{"name": "wait", "arguments": {"seconds": 0}}] * 5}
    parsed, error = agent._parse_decision(five)
    assert parsed is not None and error == "" and len(parsed.actions) == 5
    six = {"observation": "", "reasoning": "", "actions": [{"name": "wait", "arguments": {"seconds": 0}}] * 6}
    parsed, error = agent._parse_decision(six)
    assert parsed is None and "max_actions=5" in error


class _ScriptedClient:
    """Fake OpenAI client playing back a scripted sequence of outcomes."""

    def __init__(self, script):
        self._script = list(script)
        self.calls = 0
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    def _create(self, **_kwargs):
        self.calls += 1
        step = self._script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def _completion(content):
    from tests.support.model_stream import completion
    return completion(content)


def _timeout_error():
    import httpx
    import openai

    return openai.APITimeoutError(
        request=httpx.Request("POST", "https://api.test/v1/chat")
    )


def _call_test_llm(monkeypatch, client, **kwargs):
    from pbench.harnesses.common import model_client as utils

    sleeps = []
    monkeypatch.setattr(utils.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(utils, "_shared_client", lambda *args, **kw: client)
    events = []
    defaults = dict(
        api_key="test-key",
        base_url="https://api.test/v1",
        proxy_url=None,
    )
    defaults.update(kwargs)
    with record_model_calls(events.append):
        result = utils.call_llm("test-model", "system", "user", **defaults)
    return result, events, sleeps


def test_call_llm_retries_transient_failure_with_backoff(monkeypatch):
    client = _ScriptedClient([_timeout_error(), _completion('{"ok": true}')])

    result, events, sleeps = _call_test_llm(monkeypatch, client)

    assert result == {"ok": True}
    assert client.calls == 2
    assert len(sleeps) == 1 and 2.5 <= sleeps[0] <= 7.5
    assert [event["type"] for event in events] == [
        "model_request", "model_error", "model_retry_wait", "model_request", "model_response",
    ]
    assert events[1]["attempt"] == 1
    assert events[1]["error_type"] == "APITimeoutError"
    assert events[4]["attempt"] == 2


def test_call_llm_fails_fast_on_auth_error(monkeypatch):
    import httpx
    import openai

    response = httpx.Response(
        401, request=httpx.Request("POST", "https://api.test/v1/chat")
    )
    client = _ScriptedClient([
        openai.AuthenticationError("bad key", response=response, body=None),
    ])

    with pytest.raises(openai.AuthenticationError):
        _call_test_llm(monkeypatch, client)

    assert client.calls == 1


def test_call_llm_raises_after_exhausting_retries(monkeypatch):
    from pbench.harnesses.common import model_client as utils
    import openai

    client = _ScriptedClient([_timeout_error(), _timeout_error()])
    sleeps = []
    monkeypatch.setattr(utils.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(utils, "_shared_client", lambda *args, **kw: client)

    with pytest.raises(utils.RecoverableModelError):
        utils.call_llm(
            "test-model", "system", "user",
            api_key="test-key", base_url="https://api.test/v1",
            proxy_url=None, max_retries=1,
        )

    assert client.calls == 2
    assert len(sleeps) == 1 and 2.5 <= sleeps[0] <= 7.5


@pytest.mark.parametrize("content, category", [("{not json", "invalid_json"), (None, "empty_output")])
def test_complete_bad_output_counts_once_and_is_not_retried(monkeypatch, content, category):
    from pbench.harnesses.common import model_client as utils
    from pbench.harnesses.common.trace import record_model_calls
    client = _ScriptedClient([_completion(content)])
    monkeypatch.setattr(utils, "_shared_client", lambda *a, **kw: client)
    events = []
    with record_model_calls(events.append), pytest.raises(utils.ModelOutputError):
        utils.call_llm("test-model", "system", "user", api_key="test-key", proxy_url=None)
    assert client.calls == 1
    assert [e["type"] for e in events] == ["model_request", "model_response", "model_error"]
    assert events[1]["raw_text"] == (content or "")
    assert events[2]["error_category"] == category
    assert events[2]["response_complete"] is True
    assert events[2]["api_seconds"] == 0


def test_shared_client_disables_sdk_retries():
    from pbench.harnesses.common import model_client as utils

    client = utils._shared_client(
        "test-key-shared", "https://api.test/v1", None, 30.0
    )

    assert client.max_retries == 0
    assert utils._shared_client(
        "test-key-shared", "https://api.test/v1", None, 30.0
    ) is client


def test_native_agent_forwards_retry_settings_to_llm_call():
    llm = FakeLlm([{
        "observation": "Done.",
        "reasoning": "Wait.",
        "actions": [{"name": "wait", "arguments": {"seconds": 0}}],
    }])
    agent = NativeAgent(
        llm_callable=llm,
        max_retries=5,
        retry_backoff_seconds=0.5,
    )

    agent(observation(np.zeros((8, 12, 3), dtype=np.uint8)))

    assert llm.calls[0]["max_retries"] == 5
    assert llm.calls[0]["retry_backoff_seconds"] == 0.5
