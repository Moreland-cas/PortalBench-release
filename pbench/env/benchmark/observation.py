"""Configuration and structured observations for benchmark agents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from pbench.profile import profile_section


# The model feed defaults to the native engine capture dimensions. Explicit
# sizes remain supported; null preserves the actual incoming capture size.
_IMAGE_PROFILE = profile_section("image")
DEFAULT_OBS_IMAGE_SIZE = (_IMAGE_PROFILE["capture_width"], _IMAGE_PROFILE["capture_height"])


@dataclass(frozen=True)
class ObservationConfig:
    """Select environment information exposed to an agent observation."""

    console: bool = True
    # At the model boundary, publish curated global anonymous event deltas,
    # independent of visibility, perception IDs, Layout and plan.
    event_feedback: bool = True
    # Gate the whole execution block inside last_action: False leaves
    # the bare action record (what was attempted) without its outcome.
    execution_feedback: bool = True
    seen: bool = True
    predicates: bool = True
    progress: bool = True
    perception: bool = False
    # Only with perception on, expose 3-D engine geometry to the agent:
    # head_pose in proprioception and bbox_3d (plus 3-D semantic wireframes)
    # in exteroception. Without it the annotations stay 2-D only.
    geometry_3d: bool = False
    # With perception on, publish the whole-scene 3D layout as its own
    # top-level payload field (not inside perception): one engine bbox per
    # segmented instance (yaml-annotated entities, barriers, stairs, and --
    # with the plan channel -- checkpoint volumes), keyed by persistent
    # object ID, plus the head pose.
    # Neither visibility filtering nor the seen entrance gate applies; spec
    # active_when gating does: an inactive instance is absent, exactly as
    # from the snapshot. Requires stable_object_ids: the layout's only public
    # identity is the persistent ID, never a raw targetname.
    layout_3d: bool = False
    bbox_render_mode: str = "2d"
    stable_object_ids: bool = False
    # Publish the map spec's natural-language plan text as one fixed
    # run-context string, every {alias} entity mention followed by its
    # (obj_global_id). Requires the 3d layout: the parenthesized IDs name
    # layout entries, where the agent reads each object's class and box.
    solution_plan: bool = False
    # Select exactly one authored language; never silently fall back.
    solution_language: str = "zh"
    # (width, height) every model-facing image is resized to before the
    # semantic overlay is drawn; the engine capture resolution itself is
    # fixed by the benchmark profile. None keeps the native capture
    # resolution. The on-disk rgb_images archive and notebook frame
    # snapshots are resized to the same target at the observation boundary,
    # before any harness-specific historical-image resizing. Annotations are scaled
    # against the capture-height reference so they occupy the same relative
    # area at any target size.
    obs_image_size: tuple[int, int] | None = DEFAULT_OBS_IMAGE_SIZE

    def validate_agent_policy(self) -> None:
        if not isinstance(self.solution_language, str) or self.solution_language not in {"zh", "en"}:
            raise ValueError("solution_language must be 'zh' or 'en'")
        if not isinstance(self.bbox_render_mode, str) or self.bbox_render_mode not in {"2d", "3d"}:
            raise ValueError("bbox_render_mode must be '2d' or '3d'")
        if self.bbox_render_mode == "3d" and not self.perception:
            raise ValueError("bbox_render_mode: 3d requires perception: true")
        if self.geometry_3d and not self.perception:
            raise ValueError("geometry_3d requires perception: true")
        if self.bbox_render_mode == "3d" and not self.geometry_3d:
            raise ValueError(
                "bbox_render_mode: 3d draws 3-D geometry and therefore "
                "requires geometry_3d: true")
        if self.stable_object_ids and not self.perception:
            raise ValueError("stable_object_ids requires perception: true")
        if self.layout_3d and not self.perception:
            raise ValueError("layout_3d requires perception: true")
        if self.layout_3d and not self.stable_object_ids:
            raise ValueError("layout_3d requires stable_object_ids: true")
        if self.solution_plan and not self.layout_3d:
            raise ValueError("solution_plan requires layout_3d (and its prerequisites)")
        size = self.obs_image_size
        if size is not None:
            if (not isinstance(size, (tuple, list)) or len(size) != 2
                    or any(type(v) is not int or v <= 0 for v in size)):
                raise ValueError(
                    "obs_image_size must be a (width, height) pair of "
                    "positive integers or null")


@dataclass(frozen=True)
class AgentObservation:
    """One observation consumed by an agent callable.

    Console text and events are deltas since the previous observation. Seen
    objects, predicates, and progress are histories for the current life.
    ``game_time_seconds`` is authoritative VScript gameplay time, while
    ``elapsed_seconds`` is consumed budget and may additionally include Agent
    decision time according to the run configuration.
    """

    image: Any
    agent_step: int
    env_step: int
    elapsed_seconds: float
    remaining_seconds: float
    game_time_seconds: float = 0.0
    console_delta: str = ""
    new_events: tuple[Mapping[str, Any], ...] = ()
    seen_objects: tuple[str, ...] = ()
    predicate_history: tuple[Mapping[str, Any], ...] = ()
    progress_history: tuple[Mapping[str, Any], ...] = ()
    segmentation: Mapping[str, Any] | None = None
    # The grounded plan text ({alias}(obj_global_id) annotations), attached
    # by the public observation boundary when the track enables it.
    solution_plan: str | None = None
    life_id: int = 0
    policy: Mapping[str, Any] | None = None
    # Every action of the execution round behind this observation, in order:
    # each entry is {"action": {...}|None, "execution": {...}?}. The
    # action is None for a rejected decision; unexecuted trailing actions are
    # kept with a skipped execution so the round is always complete.
    last_actions: tuple[Mapping[str, Any], ...] | None = None
    # Remaining action-list submissions, independent of internal model calls.
    remaining_interactions: int | None = None
    # Archive of this delivered frame only; no private map/state path.
    image_path: str | None = None
    # Only the preceding action list: actual 1 Hz and action-boundary self poses.
    # Public only with execution feedback and 3-D perception enabled.
    pose_trace: tuple[Mapping[str, Any], ...] | None = None

    @property
    def frame_ref(self) -> dict[str, int]:
        return {"life_id": self.life_id, "env_step": self.env_step}

    @property
    def perception(self) -> Mapping[str, Any] | None:
        """Group the existing snapshot into self and external annotations."""
        if self.segmentation is None:
            return None
        return {
            "proprioception": {
                "camera_pose": self.segmentation.get("head_pose"),
                **({"player_velocity": self.segmentation["player_velocity"]}
                   if "player_velocity" in self.segmentation else {}),
            },
            "exteroception": {key: value for key, value in self.segmentation.items()
                              if key not in {"snapshot_id", "obs_id", "head_pose",
                                             "horizontal_fov_degrees",
                                             "vertical_fov_degrees",
                                             "layout_3d", "player_velocity", "image_size",
                                             "annotation_type", "coordinate_frame"}},
        }

    @property
    def layout_3d(self) -> Mapping[str, Any] | None:
        """The whole-scene layout, when the layout_3d channel is enabled."""
        return (self.segmentation.get("layout_3d")
                if self.segmentation is not None else None)

    @property
    def head_pose(self) -> Mapping[str, Any] | None:
        """Compatibility accessor; pose is stored only inside perception."""
        return self.segmentation.get("head_pose") if self.segmentation is not None else None

    @property
    def event_feedback(self) -> tuple[Mapping[str, Any], ...]:
        return self.new_events


_PUBLIC_EVENT_FIELDS = {
    "event": ("device", "trigger_function", "portal_color"),
    "seen": ("seen_entity",),
    "player_death": (),
}


def public_events(events):
    """Project existing telemetry fields without identity or relation enrichment.

    Device output selection/noise suppression lives in VScript. The baseline
    boundary additionally excludes legacy engine seen telemetry, without a
    visibility gate or post-anonymization merging of distinct events.
    """
    names = {"trigger_function": "event_name", "game_time": "game_time_seconds"}
    return tuple({names.get(key, key): event[key] for key in (
        "event_type", "game_time", *_PUBLIC_EVENT_FIELDS[event["event_type"]]
    ) if key in event} for event in events if event.get("event_type") in _PUBLIC_EVENT_FIELDS)


__all__ = ["AgentObservation", "ObservationConfig"]
