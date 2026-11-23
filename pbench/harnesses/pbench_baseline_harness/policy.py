"""Validated observation policy for the default harness's prompts."""
from __future__ import annotations

from dataclasses import dataclass
from pbench.env.benchmark.observation import DEFAULT_OBS_IMAGE_SIZE


@dataclass(frozen=True)
class PromptPolicy:
    """Which observation channels a run enables; drives prompt assembly.

    Field names mirror ``ObservationConfig`` accessors so the experiment
    layer can convert with ``PromptPolicy.from_observation``; defaults
    match the suite template's default arm. Game knowledge, the goal, the
    action catalog, and the run lifecycle are flag-independent and always
    render.
    """

    perception: bool = True
    geometry_3d: bool = False
    layout_3d: bool = False
    event_feedback: bool = True
    execution_feedback: bool = True
    stable_object_ids: bool = False
    solution_plan: bool = False
    obs_image_size: tuple[int, int] | None = DEFAULT_OBS_IMAGE_SIZE

    def validate(self) -> None:
        """Share channel dependencies with the actual observation boundary."""
        from pbench.env.benchmark.observation import ObservationConfig

        ObservationConfig(
            perception=self.perception,
            geometry_3d=self.geometry_3d, layout_3d=self.layout_3d,
            stable_object_ids=self.stable_object_ids, solution_plan=self.solution_plan,
        ).validate_agent_policy()

    @classmethod
    def from_observation(cls, observation) -> "PromptPolicy":
        return cls(
            perception=bool(observation.perception),
            geometry_3d=bool(observation.geometry_3d),
            layout_3d=bool(observation.layout_3d),
            event_feedback=bool(observation.event_feedback),
            execution_feedback=bool(observation.execution_feedback),
            stable_object_ids=bool(observation.stable_object_ids),
            solution_plan=bool(observation.solution_plan),
            obs_image_size=observation.obs_image_size,
        )
