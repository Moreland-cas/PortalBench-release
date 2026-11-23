"""Own notebook state here, keeping the evaluator independent of its design."""
from __future__ import annotations

import copy

from pbench.harnesses.base import HarnessResult
from .config import configure_harness
from pbench.harnesses.pbench_baseline_harness.memory import (
    AgentMemory, MemoryStats, apply_memory_update,
)
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation


class BaselineHarness:
    reconstructible_model_requests = True

    def __init__(self, decision_agent):
        self.decision_agent = decision_agent
        self.memory_budget = decision_agent.memory_budget
        self.memory = AgentMemory()
        self.memory_stats = MemoryStats()
        self.frames = {}
        self.memory_update_feedback = None
        self.last_model_observation = None
        self.memory_description = ("model_managed_bounded_memory" if self.memory_budget.enabled
                                   else "stateless_without_memory")
        from pbench.harnesses.pbench_baseline_harness.actions import decision_schema
        self.output_schema = decision_schema(
            max_actions=decision_agent.max_actions_per_decision,
            include_grounded=decision_agent.grounded_control)

    def __getattr__(self, name):
        # Compatibility for supervisor diagnostics; not part of the contract.
        return getattr(self.decision_agent, name)

    def __call__(self, observation):
        key = (observation.life_id, observation.env_step)
        memory_images = tuple(
            {**self.frames[(item["life_id"], item["env_step"])], **item}
            for item in self.memory.images
        )
        model_observation = ModelObservation.from_environment(
            observation, memory=self.memory.public_payload(), memory_images=memory_images,
            memory_update_feedback=self.memory_update_feedback)
        self.last_model_observation = model_observation
        actions = self.decision_agent(model_observation)
        events = ()
        if self.memory_budget.enabled:
            self.memory, report = apply_memory_update(
                self.memory, self.decision_agent.last_memory_update,
                self.memory_budget, {*self.frames, key})
            issues = [*report["errors"], *report["warnings"]]
            if report["text_truncated_chars"]:
                issues.append(f"text truncated by {report['text_truncated_chars']} characters")
            issues.extend(f"image dropped: {item['reason']}" for item in report["dropped_images"])
            self.memory_update_feedback = (
                {"status": "rejected" if report["update"] == "kept_previous" else "repaired",
                 "issues": list(dict.fromkeys(issues))}
                if issues else None)
            # Commit only retained frames; logging paths are never memory storage.
            retained = {}
            for item in self.memory.images:
                frame_key = (item["life_id"], item["env_step"])
                if frame_key == key:
                    camera_pose = ((observation.perception or {}).get("proprioception") or {}).get("camera_pose")
                    retained[frame_key] = {
                        **observation.frame_ref,
                        "game_time_seconds": observation.game_time_seconds,
                        "image": copy.deepcopy(observation.image),
                        **({"camera_pose": copy.deepcopy(camera_pose)}
                           if camera_pose is not None else {}),
                    }
                else:
                    retained[frame_key] = self.frames[frame_key]
            self.frames = retained
            self.memory_stats.observe(report)
            events = ({"type": "memory_update", "memory": self.memory.public_payload(),
                       "report": report},)
        return HarnessResult(
            actions=actions, error=self.decision_agent.last_decision_error,
            events=events, metrics={"memory": self.memory_stats.summary(
                self.memory, self.memory_budget)})


def create_harness(config):
    from pbench.harnesses.pbench_baseline_harness.decision import create_agent
    return BaselineHarness(create_agent(config))
