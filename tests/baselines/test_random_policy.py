from __future__ import annotations

import json

import numpy as np
import pytest

from pbench.env.benchmark.actions import ActionBatch
from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
from pbench.control.actions import validate_json
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.experiments.run_config import load_experiment_config
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent, create_agent
from pbench.harnesses.pbench_baseline_harness.random_policy import (
    DEFAULT_RANDOM_MODEL_NAME,
    RandomHeuristicLlm,
    parse_random_settings,
)
from pbench.harnesses.common.trace import record_model_calls
from pbench.harnesses.common.model_client import call_llm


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


def semantic_payload(objects=(), **scalar_overrides):
    exteroception = {
        "image_size": [852, 480],
        "annotation_type": "engine_object_boxes",
        "objects": list(objects),
    }
    payload = {
        "life_id": 0,
        "env_step": 3,
        "game_time_seconds": 12.5,
        "remaining_seconds": 240.0,
        "perception": {
            "proprioception": {
                "head_pose": {"position": [0, 0, 64], "forward": [1, 0, 0],
                              "up": [0, 0, 1]},
                "horizontal_fov_degrees": 90.0,
                "vertical_fov_degrees": 59.0,
            },
            "exteroception": exteroception,
        },
    }
    payload.update(scalar_overrides)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def user_prompt_for(fake, payload_text):
    return fake(user_prompt=payload_text, system_prompt="system",
                model_name=DEFAULT_RANDOM_MODEL_NAME, user_image_refs=[
                    {"life_id": 0, "env_step": 3}])


def assert_valid_decision(decision, *, max_actions=5, include_grounded=False):
    assert isinstance(decision, dict)
    assert isinstance(decision["observation"], str) and decision["observation"]
    assert isinstance(decision["reasoning"], str) and decision["reasoning"]
    validate_json(
        decision,
        decision_schema(max_actions=max_actions,
                        include_grounded=include_grounded),
    )
    ActionBatch.from_value(decision).validate(
        max_actions=max_actions, allow_grounded=include_grounded)





class TestParseRandomSettings:
    def test_off_by_default(self):
        assert parse_random_settings({"name": "gpt-6-luna"}) is None
        assert parse_random_settings({"name": "gpt-6-luna", "random": False}) is None

    def test_bool_and_mapping_forms(self):
        settings = parse_random_settings({"name": "m", "random": True})
        assert settings is not None
        assert settings.seed is None
        assert settings.random_ratio == 0.3
        assert settings.latency_seconds == (0.0, 0.0)
        assert settings.doors_headstart == 0
        tuned = parse_random_settings({
            "name": "m",
            "random": {"seed": 7, "random_ratio": 0.5,
                         "latency_seconds": [0.0, 0.0],
                         "doors_headstart": 2},
        })
        assert (tuned.seed, tuned.random_ratio, tuned.latency_seconds,
                tuned.doors_headstart) == (7, 0.5, (0.0, 0.0), 2)

    def test_random_model_name_prefix_enables(self):
        settings = parse_random_settings({"name": "random"})
        assert settings is not None
        assert parse_random_settings({"name": "gpt-6-luna"}) is None

    @pytest.mark.parametrize("value", [
        {"random": {"seed": "seven"}},
        {"random": {"random_ratio": 1.5}},
        {"random": {"latency_seconds": [2.0, 1.0]}},
        {"random": {"latency_seconds": [0.1]}},
        {"random": {"doors_headstart": -1}},
        {"random": {"doors_headstart": True}},
        {"random": {"doors_headstart": "two"}},
        {"random": {"unknown_key": 1}},
        {"random": "yes"},
    ])
    def test_malformed_values_raise(self, value):
        with pytest.raises(ValueError):
            parse_random_settings(value)


class TestDecisionShape:
    def test_decisions_pass_schema_across_inputs(self):
        fake = RandomHeuristicLlm(seed=1, latency_seconds=(0.0, 0.0))
        prompts = [
            semantic_payload(),
            semantic_payload(objects=[
                {"obj_frame_id": 1, "semantic_class": "weighted_cube",
                 "bbox_2d": [0.3, 0.3, 0.5, 0.6]},
                {"obj_frame_id": 2, "semantic_class": "pedestal_button",
                 "bbox_2d": [0.6, 0.4, 0.7, 0.55]},
            ]),
            semantic_payload(objects=[
                {"obj_frame_id": 3, "semantic_class": "shootable_plane",
                 "bbox_2d": [0.0, 0.0, 1.0, 1.0]},
            ]),
            json.dumps({"life_id": 0, "env_step": 1, "remaining_seconds": 10.0}),
            "not json at all",
        ]
        for _ in range(40):
            for prompt in prompts:
                assert_valid_decision(
                    user_prompt_for(fake, prompt), include_grounded=True)

    def test_seed_makes_calls_deterministic(self):
        def run():
            fake = RandomHeuristicLlm(seed=42, latency_seconds=(0.0, 0.0))
            return [user_prompt_for(fake, semantic_payload())
                    for _ in range(10)]

        assert run() == run()

    def test_doors_headstart_targets_visible_door_then_stops(self):
        fake = RandomHeuristicLlm(
            seed=1, latency_seconds=(0.0, 0.0), doors_headstart=2,
            grounded_control=True)
        prompt = semantic_payload(objects=[
            {"obj_frame_id": 2, "semantic_class": "exit_door",
             "bbox_2d": [0.7, 0.4, 0.8, 0.8]},
            {"obj_frame_id": 3, "semantic_class": "pre_entrance_door",
             "bbox_2d": [0.4, 0.4, 0.6, 0.9]},
            {"obj_frame_id": 5, "semantic_class": "pedestal_button",
             "bbox_2d": [0.05, 0.05, 0.15, 0.2]},
        ])
        first = user_prompt_for(fake, prompt)
        assert first["actions"] == [
            {"name": "traverse_door", "arguments": {"obj_frame_id": 3}}]
        assert_valid_decision(first, include_grounded=True)
        second = user_prompt_for(fake, prompt)
        assert second["actions"][0]["name"] == "traverse_door"
        third = user_prompt_for(fake, prompt)
        assert all(a["name"] != "traverse_door" for a in third["actions"])

    def test_doors_headstart_without_visible_door_searches(self):
        fake = RandomHeuristicLlm(
            seed=1, latency_seconds=(0.0, 0.0), doors_headstart=1)
        decision = user_prompt_for(fake, semantic_payload())
        assert decision["actions"][0]["name"] == "turn"
        assert_valid_decision(decision)

    def test_trace_events_pair_like_call_llm(self):
        fake = RandomHeuristicLlm(seed=3, latency_seconds=(0.0, 0.0))
        events = []
        with record_model_calls(events.append):
            decision = user_prompt_for(fake, semantic_payload())
        kinds = [event["type"] for event in events]
        assert kinds == ["model_request", "model_response"]
        request = events[0]["request"]
        assert request["random"] is True
        assert request["messages"][1]["content"][0]["text"].startswith("{")
        assert events[0]["request"]["messages"][1]["content"][1] == {
            "type": "image_file", "frame": {"life_id": 0, "env_step": 3}}
        response = events[1]
        assert response["finish_reason"] == "stop"
        assert json.loads(response["raw_text"]) == decision
        assert response["usage"]["total_tokens"] == (
            response["usage"]["prompt_tokens"]
            + response["usage"]["completion_tokens"])
        assert response["usage"]["prompt_tokens"] > 0
        assert response["api_seconds"] >= 0.0

    def test_memory_update_appears_periodically(self):
        fake = RandomHeuristicLlm(seed=5, memory_enabled=True,
                                latency_seconds=(0.0, 0.0))
        decisions = [user_prompt_for(fake, semantic_payload())
                     for _ in range(10)]
        updates = [item.get("memory") for item in decisions
                   if item.get("memory") is not None]
        assert updates
        assert all(isinstance(item["text"], str) and item["text"]
                   for item in updates)
        no_memory = RandomHeuristicLlm(seed=5, memory_enabled=False,
                                     latency_seconds=(0.0, 0.0))
        decisions = [user_prompt_for(no_memory, semantic_payload())
                     for _ in range(10)]
        assert all("memory" not in item for item in decisions)


class TestHeuristicBehavior:
    def test_button_target_gets_aim_and_press(self):
        fake = RandomHeuristicLlm(seed=0, grounded_control=True, latency_seconds=(0.0, 0.0))
        objects = [
            {"obj_frame_id": 1, "semantic_class": "weighted_cube",
             "bbox_2d": [0.1, 0.1, 0.25, 0.35]},
            {"obj_frame_id": 4, "semantic_class": "pedestal_button",
             "bbox_2d": [0.55, 0.4, 0.75, 0.6]},
        ]
        decisions = [user_prompt_for(fake, semantic_payload(objects=objects))
                     for _ in range(20)]
        aimed_presses = [
            item for item in decisions
            if [action["name"] for action in item["actions"]] == ["aim_at_image_point", "press_button"]
        ]
        assert aimed_presses
        for item in aimed_presses:
            image_xy = item["actions"][0]["arguments"]["image_xy"]
            assert image_xy == pytest.approx([0.65, 0.5], abs=1e-3)

    def test_egocentric_targeting_uses_only_legal_body_actions(self):
        fake = RandomHeuristicLlm(seed=0, grounded_control=False,
                                 latency_seconds=(0.0, 0.0))
        for cls in ("pedestal_button", "weighted_cube", "shootable_plane", "exit_door"):
            payload = semantic_payload(objects=[{
                "obj_frame_id": 4, "semantic_class": cls,
                "bbox_2d": [0.55, 0.4, 0.75, 0.6]}])
            for _ in range(15):
                decision = user_prompt_for(fake, payload)
                assert_valid_decision(decision)
                assert all(action["name"] != "aim_at_image_point" for action in decision["actions"])

    def test_failed_last_action_triggers_viewpoint_change(self):
        fake = RandomHeuristicLlm(seed=2, latency_seconds=(0.0, 0.0))
        prompt = semantic_payload(objects=[
            {"obj_frame_id": 1, "semantic_class": "pedestal_button",
             "bbox_2d": [0.4, 0.4, 0.6, 0.6]},
        ], action_feedback={"last_actions": [{
            "action": {"name": "press_button", "arguments": {}},
            "execution": {"status": "error", "detail": "out of range"},
        }]})
        decisions = [user_prompt_for(fake, prompt) for _ in range(10)]
        assert all(item["actions"][0]["name"] == "turn" for item in decisions)

    def test_random_ratio_one_still_emits_valid_actions(self):
        fake = RandomHeuristicLlm(seed=9, random_ratio=1.0,
                                latency_seconds=(0.0, 0.0))
        for _ in range(20):
            assert_valid_decision(
                user_prompt_for(fake, semantic_payload()))


class TestAgentWiring:
    def test_create_agent_swaps_llm_callable_for_random(self):
        from pbench.harnesses.base import HarnessConfig as AgentConfig

        config = AgentConfig(
            method="pbench_baseline_harness",
            goal="reach the exit",
            settings={"model": {"name": "random", "random": True},
                      "max_actions_per_decision": 5,
                      "grounded_control": False},
        )
        agent = create_agent(config)
        assert isinstance(agent._llm, RandomHeuristicLlm)
        assert agent.model_name == "random"

    def test_create_agent_keeps_call_llm_without_flag(self):
        from pbench.harnesses.base import HarnessConfig as AgentConfig

        config = AgentConfig(
            method="pbench_baseline_harness",
            goal="reach the exit",
            settings={"model": {"name": "gpt-6-luna"}},
        )
        agent = create_agent(config)
        assert agent._llm is call_llm

    def test_random_agent_through_native_agent_call_path(self):
        from pbench.harnesses.base import HarnessConfig as AgentConfig

        config = AgentConfig(
            method="pbench_baseline_harness",
            goal="reach the exit",
            settings={"model": {"name": "random",
                                "random": {"seed": 1,
                                             "latency_seconds": [0.0, 0.0]}}},
        )
        agent = create_agent(config)
        events = []
        with record_model_calls(events.append):
            action = agent(observation(np.zeros((8, 12, 3), dtype=np.uint8)))
        assert action is not None
        assert_valid_decision(agent.last_raw_response)
        assert [event["type"] for event in events] == [
            "model_request", "model_response"]


class TestConfigLoader:
    @staticmethod
    def _write_config(tmp_path, model_yaml):
        (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
        (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
        config = tmp_path / "experiment.yaml"
        config.write_text(
            "runtime_config: runtime.yaml\n"
            "environment:\n"
            "  map_yaml: map.yaml\n"
            "agent:\n"
            "  method: pbench_baseline_harness\n"
            "agent_model:\n"
            f"  {model_yaml}\n",
            encoding="utf-8",
        )
        return config

    def test_loader_accepts_random_and_wires_the_random_callable(self, tmp_path):
        config = self._write_config(
            tmp_path,
            "name: random\n"
            "  random: {seed: 3, random_ratio: 0.5, "
            "latency_seconds: [0.0, 0.0]}",
        )
        loaded = load_experiment_config(config)
        assert loaded.agent.settings["model"]["random"] == {
            "seed": 3, "random_ratio": 0.5, "latency_seconds": [0.0, 0.0]}
        agent = create_agent(loaded.agent)
        assert isinstance(agent._llm, RandomHeuristicLlm)
        assert agent._llm.random_ratio == 0.5
        assert agent._llm.latency_seconds == (0.0, 0.0)

    def test_loader_rejects_unknown_random_subkey(self, tmp_path):
        config = self._write_config(
            tmp_path, "name: random\n  random: {bogus: 1}")
        with pytest.raises(ValueError, match="bogus"):
            load_experiment_config(config)

    def test_loader_rejects_dashed_spelling(self, tmp_path):
        config = self._write_config(tmp_path, "name: m\n  random-policy: true")
        with pytest.raises(ValueError, match="unknown key"):
            load_experiment_config(config)
