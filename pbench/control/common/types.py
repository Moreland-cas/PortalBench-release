"""Public control values, independent of controllers and platform adapters."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Literal, Mapping, TypeAlias
from pbench.control.common.geometry import Point2, Point3, as_point3
from pbench.profile import profile_section

# The benchmark profile is the single source for these defaults; the key set
# is checked against the dataclass fields right after the class body so a
# profile typo fails at import instead of silently re-defaulting a field.
_CONTROL_PROFILE = profile_section("control")

InstanceVisibilityMode: TypeAlias = Literal["all_corners", "nearest_corner"]

@dataclass(frozen=True, slots=True)
class ControlResult:
    """Outcome of a closed-loop view or movement action."""

    ok: bool
    reason: str = ""
    final_distance: float | None = None
    # True marks an interface-level refusal before any execution started
    # (validation, budget, completed task), as opposed to a controller that
    # ran and failed.
    rejected: bool = False
    # A door crossing invalidates the decision frame, even when input succeeds.
    requires_observation: bool = False


@dataclass(frozen=True, slots=True)
class ControlConfig:
    """Parameters shared by view alignment and forward movement."""

    tick_hz: float = _CONTROL_PROFILE["tick_hz"]
    view_query_interval_s: float = _CONTROL_PROFILE["view_query_interval_s"]
    view_query_near_error_deg: float = _CONTROL_PROFILE["view_query_near_error_deg"]
    view_near_error_deg: float = _CONTROL_PROFILE["view_near_error_deg"]
    view_near_gain: float = _CONTROL_PROFILE["view_near_gain"]
    view_max_step_deg: float = _CONTROL_PROFILE["view_max_step_deg"]
    turn_tolerance_ratio: float = _CONTROL_PROFILE["turn_tolerance_ratio"]
    turn_min_tolerance_deg: float = _CONTROL_PROFILE["turn_min_tolerance_deg"]
    aim_reference_distance_units: float = _CONTROL_PROFILE["aim_reference_distance_units"]
    aim_reference_tolerance_deg: float = _CONTROL_PROFILE["aim_reference_tolerance_deg"]
    aim_min_tolerance_deg: float = _CONTROL_PROFILE["aim_min_tolerance_deg"]
    aim_max_tolerance_deg: float = _CONTROL_PROFILE["aim_max_tolerance_deg"]
    aim_moving_tolerance_deg: float = _CONTROL_PROFILE["aim_moving_tolerance_deg"]
    aim_moving_speed_threshold_units_per_s: float = _CONTROL_PROFILE["aim_moving_speed_threshold_units_per_s"]

    view_no_progress_timeout_s: float = _CONTROL_PROFILE["view_no_progress_timeout_s"]
    view_min_progress_deg: float = _CONTROL_PROFILE["view_min_progress_deg"]
    view_timeout_s: float = _CONTROL_PROFILE["view_timeout_s"]
    yaw_tolerance_deg: float = _CONTROL_PROFILE["yaw_tolerance_deg"]
    pitch_tolerance_deg: float = _CONTROL_PROFILE["pitch_tolerance_deg"]
    max_mouse_units_per_tick: int = _CONTROL_PROFILE["max_mouse_units_per_tick"]
    mouse_degrees_per_unit: float = _CONTROL_PROFILE["mouse_degrees_per_unit"]
    yaw_mouse_sign: float = _CONTROL_PROFILE["yaw_mouse_sign"]
    pitch_mouse_sign: float = _CONTROL_PROFILE["pitch_mouse_sign"]

    # Portal 2 uses a 90-degree Source FOV based on a 4:3 frame. At 16:9 the
    # corresponding actual horizontal FOV is approximately 106.26 degrees.
    image_horizontal_fov_deg: float = _CONTROL_PROFILE["image_horizontal_fov_deg"]
    image_aspect_ratio: float = _CONTROL_PROFILE["image_aspect_ratio"]

    move_query_interval_far_s: float = _CONTROL_PROFILE["move_query_interval_far_s"]
    move_query_interval_near_s: float = _CONTROL_PROFILE["move_query_interval_near_s"]
    move_query_near_distance_units: float = _CONTROL_PROFILE["move_query_near_distance_units"]
    move_no_progress_timeout_s: float = _CONTROL_PROFILE["move_no_progress_timeout_s"]
    move_min_progress_far_units: float = _CONTROL_PROFILE["move_min_progress_far_units"]
    move_min_progress_near_units: float = _CONTROL_PROFILE["move_min_progress_near_units"]
    move_approach_timeout_s: float = _CONTROL_PROFILE["move_approach_timeout_s"]
    move_tap_radius: float = _CONTROL_PROFILE["move_tap_radius"]
    move_tap_duration: float = _CONTROL_PROFILE["move_tap_duration"]
    move_tap_interval: float = _CONTROL_PROFILE["move_tap_interval"]
    move_release_drift_time_s: float = _CONTROL_PROFILE["move_release_drift_time_s"]
    move_settle_speed_units_per_s: float = _CONTROL_PROFILE["move_settle_speed_units_per_s"]
    move_settle_time_s: float = _CONTROL_PROFILE["move_settle_time_s"]
    walk_xy_only: bool = _CONTROL_PROFILE["walk_xy_only"]

    interaction_approach_distance_units: float = _CONTROL_PROFILE["interaction_approach_distance_units"]
    placement_player_approach_distance_units: float = _CONTROL_PROFILE["placement_player_approach_distance_units"]
    portal_approach_standoff_units: float = _CONTROL_PROFILE["portal_approach_standoff_units"]
    walk_speed_units_per_s: float = _CONTROL_PROFILE["walk_speed_units_per_s"]
    portal_enter_hold_constant_s: float = _CONTROL_PROFILE["portal_enter_hold_constant_s"]
    pre_entrance_crossing_hold_s: float = _CONTROL_PROFILE["pre_entrance_crossing_hold_s"]
    beam_enter_hold_constant_s: float = _CONTROL_PROFILE["beam_enter_hold_constant_s"]
    faith_plate_enter_hold_constant_s: float = _CONTROL_PROFILE["faith_plate_enter_hold_constant_s"]
    cube_button_min_distance: float = _CONTROL_PROFILE["cube_button_min_distance"]
    placement_max_adjustments: int = _CONTROL_PROFILE["placement_max_adjustments"]
    placement_face_distance: float = _CONTROL_PROFILE["placement_face_distance"]
    placement_tap_distance: float = _CONTROL_PROFILE["placement_tap_distance"]
    placement_coarse_hold_s: float = _CONTROL_PROFILE["placement_coarse_hold_s"]
    placement_xy_tolerance: float = _CONTROL_PROFILE["placement_xy_tolerance"]
    placement_pre_drop_delay_s: float = _CONTROL_PROFILE["placement_pre_drop_delay_s"]
    placement_release_timeout_s: float = _CONTROL_PROFILE["placement_release_timeout_s"]
    button_aim_height_offset: float = _CONTROL_PROFILE["button_aim_height_offset"]
    cube_button_aim_height_offset: float = _CONTROL_PROFILE["cube_button_aim_height_offset"]
    floor_button_position_tolerance_units: float = _CONTROL_PROFILE["floor_button_position_tolerance_units"]
    instant_action_post_delay_s: float = _CONTROL_PROFILE["instant_action_post_delay_s"]

    # Portal traversal. ``forward`` is the portal's local X/opening normal.
    portal_floor_normal_z: float = _CONTROL_PROFILE["portal_floor_normal_z"]
    portal_floor_clearance: float = _CONTROL_PROFILE["portal_floor_clearance"]
    portal_max_interact_distance: float = _CONTROL_PROFILE["portal_max_interact_distance"]
    portal_floor_exit_strafe_key: Literal["a", "d"] = _CONTROL_PROFILE["portal_floor_exit_strafe_key"]
    portal_floor_exit_strafe_duration_s: float = _CONTROL_PROFILE["portal_floor_exit_strafe_duration_s"]
    portal_post_traversal_level_pitch_delay_s: float = _CONTROL_PROFILE["portal_post_traversal_level_pitch_delay_s"]


_control_field_names = {field.name for field in fields(ControlConfig)}
if set(_CONTROL_PROFILE) != _control_field_names:
    raise ValueError(
        "benchmark_profile.yaml 'control' section must list exactly the "
        f"ControlConfig fields; unknown: "
        f"{sorted(set(_CONTROL_PROFILE) - _control_field_names)}, missing: "
        f"{sorted(_control_field_names - set(_CONTROL_PROFILE))}"
    )


@dataclass(frozen=True, slots=True)
class PlayerPose:
    origin: Point3
    angles: Point3
    eye_position: Point3
    eye_angles: Point3
    raw: Mapping[str, Any]

    @property
    def velocity(self) -> Point3 | None:
        """Engine velocity, including vertical motion; absent in older runtimes."""
        value = self.raw.get("velocity")
        return None if value is None else as_point3(value)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> PlayerPose:
        # Messages stay stable: payloads carry absolute world coordinates and
        # exception text can surface in agent-visible feedback. Callers log
        # the raw payload through GameController._debug when rejecting it.
        if not payload.get("ok") or not payload.get("view_ready"):
            raise RuntimeError("player pose is unavailable")
        try:
            return cls(
                origin=as_point3(payload["origin"]),
                angles=as_point3(payload["angles"]),
                eye_position=as_point3(payload["eye_position"]),
                eye_angles=as_point3(payload["eye_angles"]),
                raw=payload,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("player pose is incomplete") from exc


@dataclass(frozen=True, slots=True)
class EntityRef:
    """Stable identity for an entity selected from a map observation.

    The public mapping form uses only ``{"targetname": str | None,
    "entity_index": int | None}``.  At least one identifier is required.  A
    non-empty ``targetname`` takes precedence when resolving an entity;
    otherwise its ``entity_index`` is used.
    """

    targetname: str | None = None
    entity_index: int | None = None

    def __post_init__(self) -> None:
        if self.targetname is not None and not isinstance(self.targetname, str):
            raise TypeError("targetname must be a string or None")
        if self.targetname == "":
            object.__setattr__(self, "targetname", None)
        if self.entity_index is not None and (
            isinstance(self.entity_index, bool)
            or not isinstance(self.entity_index, int)
            or self.entity_index < 0
        ):
            raise ValueError("entity_index must be a non-negative integer or None")
        if self.targetname is None and self.entity_index is None:
            raise ValueError("at least one of targetname or entity_index is required")

    @classmethod
    def from_value(
        cls,
        value: EntityRef | Mapping[str, Any],
        *,
        parameter_name: str = "entity_info",
    ) -> EntityRef:
        """Parse an ``EntityRef`` or its public mapping representation."""
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError(f"{parameter_name} must be an EntityRef or mapping")
        if "target_name" in value:
            raise ValueError(f"{parameter_name} must use targetname")
        if "ent_index" in value or "entindex" in value:
            raise ValueError(
                f"{parameter_name} must use the exact key 'entity_index', "
                "not 'ent_index' or 'entindex'"
            )
        try:
            return cls(
                targetname=value.get("targetname"),
                entity_index=value.get("entity_index"),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid {parameter_name}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class MovementTarget:
    """One decision-frame ray hit; a door terminates the local route."""

    point: Point3
    door: EntityRef | None = None


@dataclass(frozen=True, slots=True)
class InstanceRef:
    """Stable-within-map identity for one supported Source entity."""

    entity_index: int | None
    classname: str
    targetname: str

    def __post_init__(self) -> None:
        if not isinstance(self.targetname, str):
            raise TypeError("targetname must be a string")


@dataclass(frozen=True, slots=True)
class ProjectedInstance:
    """Projected box edges in normalized image coordinates."""

    instance_id: int
    targetname: str
    classname: str = ""
    entity_index: int | None = 0
    segments: tuple[tuple[Point2, Point2], ...] = ()
    bbox_2d: tuple[float, float, float, float] | None = None
    model: str | None = None
    # prop_portal only: whether both portal colors are currently placed.
    portal_pair_active: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.targetname, str):
            raise TypeError("targetname must be a string")


@dataclass(frozen=True, slots=True)
class InstanceProjectionResult:
    """Projected instances and their instance-ID to targetname lookup."""

    instances: tuple[ProjectedInstance, ...]
    instance_id_to_targetname: Mapping[int, str]

    def __post_init__(self) -> None:
        if self.instance_id_to_targetname is None:
            raise TypeError("instance_id_to_targetname is required")
