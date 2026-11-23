def test_system_prompt_documents_the_locomotion_model():
    from pbench.harnesses.pbench_baseline_harness.prompts import AGENT_PROTOCOL_VERSION, build_agent_system_prompt

    prompt = build_agent_system_prompt(grounded_control=True)
    flat = " ".join(prompt.split())
    assert AGENT_PROTOCOL_VERSION >= 72
    # Physical references have one home, separate from action semantics.
    assert prompt.count("# Spatial and motion reference\n") == 1
    assert prompt.count("### Action execution semantics\n") == 1
    assert "### Movement dynamics" not in prompt
    assert prompt.index("## Action catalog") < prompt.index("# Game mechanics") < prompt.index("# Spatial and motion reference")
    assert prompt.index("### Action execution semantics") < prompt.index("### Targets")
    assert "175 unit/s" in prompt
    assert prompt.count("175 unit/s") == 1
    assert "instantaneous speed" in prompt
    assert "Source units per second" not in prompt
    assert "roughly 0.1-0.2 s" in flat
    assert "about 1.25 s" in flat
    assert "about 800 unit/s" in flat
    assert "about 0.4 s and 29 unit" in flat
    assert "roughly five grid blocks" in flat
    assert "600 unit/s^2" in flat
    assert "Black walls and floors" in flat
    assert "not every visible tile is 128 unit" in flat
    assert "64 unit while fully standing and 28 unit while fully crouched" in flat
    assert "not the full collision-hull height" in flat
    assert "F+272" in flat and "F+325" in flat
    assert "not fixed bounce heights" in flat
    assert "airborne WASD input can make limited changes" in flat
    # v58: sample rays use the movement-blocking trace, grates and light
    # bridges included.
    assert "{walk_speed}" not in prompt
    # v35 control dynamics and worked examples, with no retired names.
    assert "Movement keys do not stay held across actions" in flat
    assert "does not wait for the apex or landing" in flat
    assert "pausing between actions and for observation preserves" in flat
    assert "Portals preserve speed" in flat
    assert "crouch keeps Ctrl held" in flat
    # v63: crouched movement is roughly a third of standing speed.
    assert "roughly a third of standing speed" in flat
    assert "about three times the travel time" in flat
    assert "## Action examples" in prompt
    assert '"name":"aim_at_image_point"' in prompt
    assert '"name":"jump"' in prompt
    assert "navigate_to_image_point" not in prompt
    assert "- aim_at " not in prompt
    assert "- move_to " not in prompt
    assert "- throw " not in prompt
    # v39: the renamed move_to states its capability boundaries up front.
    # Movement-specific behavior is now documented directly in its catalog entry.
    assert "No path planning, obstacle avoidance or hazard detection" in flat
    assert "not projected to a walkable floor" in flat
    assert "Rays stop at glass, grates, portal surfaces, light bridges and doors" in flat
    # The walker preserves pitch during movement. Successful ordinary
    # image navigation levels it after stopping.
    assert "geometric center" in flat
    assert "Turn in place toward the selected surface hit, then walk straight toward it and settle" in flat
    assert "Intermediate approach and crossing stages may return with nonzero velocity" in flat
    assert "Every crossing attempt ends the round" in flat
    assert "then briefly hold forward" not in flat
    assert "level pitch before moving and after successful completion" in flat
    # v37: turn axes are decoupled -- each turn preserves the other axis.
    assert "the other axis is preserved" in flat
    # v36: portal-aware perception notes and the compressed worked examples.
    assert "engine rays never pass through portals" in flat
    assert "no current visible detection or actionable obj_frame_id" in flat
    assert "Running jump over a gap" in prompt
    assert "Stop the list before a step whose choice or target requires a new observation" in flat
    assert '"keys":["s"],"seconds":0.1' in prompt
    assert '"name":"wait","arguments":{"seconds":1.0}' in prompt


def test_prompt_explicitly_freezes_the_whole_action_list_to_the_decision_view():
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(grounded_control=True,
        policy=PromptPolicy(perception=True, stable_object_ids=False))
    flat = " ".join(prompt.split())
    assert "All image_xy targets in one action list are resolved together" in flat
    assert "not a pixel in the view after moving" in flat
    assert "request a fresh observation" in flat
    assert "obj_frame_id, a positive integer" in flat
    assert "No stable object IDs are supplied; obj_frame_id remains available" in flat


def test_egocentric_prompt_does_not_reference_grounded_actions():
    from pbench.control.actions.catalog import grounded_specs
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(grounded_control=False)
    for spec in grounded_specs():
        assert spec.name not in prompt
    assert "Use turn to adjust the view from visual evidence" in prompt
    assert "engine rays never pass through portals" in prompt


def test_grounded_prompt_explains_portal_image_target_limits():
    from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

    prompt = build_agent_system_prompt(grounded_control=True)
    assert "aim_at_entity cannot target it" in prompt
    assert "aim_at_image_point binds to a fixed world hit on this side" in prompt
    assert "moving before aiming can change its apparent alignment" in prompt
    assert "move_to_image_point targets the portal surface" in prompt
