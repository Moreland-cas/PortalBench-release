from __future__ import annotations

from pbench.control.common.execution_context import execution_sleep, execution_command

import json
import math
import time
from typing import Any, Mapping, Sequence

from pbench.control.common.types import (
    ControlResult,
    ControlConfig,
    PlayerPose,
    EntityRef,
    InstanceRef,
    ProjectedInstance,
    InstanceProjectionResult,
    InstanceVisibilityMode,
)
from pbench.control.perception.protocol import (
    PERCEPTION_MAX_DISTANCE,
    SUPPORTED_INSTANCE_CLASSNAMES,
    DEFAULT_INSTANCE_CLASSNAMES,
)
from pbench.control.perception.queries import InstanceQueries
from pbench.control.perception.rendering import draw_instance_bboxes
from . import world_queries, view, movement, interaction, door


class GameController:
    """Closed-loop view and forward-motion controller for an existing game.

    The controller is built on the low-level input and console adapters from
    ``pbench.env``.
    """

    def __init__(
        self,
        input_controller,
        console,
        *,
        config: ControlConfig | None = None,
        ensure_vscript: bool = True,
    ):
        self.window_controller = input_controller
        self.input_controller = getattr(input_controller, "input", input_controller)
        self.console = console
        self.config = config or ControlConfig()
        # Crouching is a persistent input state: it remains active across
        # movement and view-control calls until ``uncrouch`` releases
        # Ctrl.  Keep the state here so both public calls are idempotent.
        self._crouch_mode_active = False
        self.perception = InstanceQueries(
            lambda *args, **kwargs: execution_command(self.console, *args, **kwargs),
            lambda: self._wait_for_player_view_ready(),
        )
        if ensure_vscript:
            self._ensure_vscript_api()

    def persistent_input_keys(self) -> frozenset[str]:
        """Keys held by persistent modes that survive per-action releases."""
        return frozenset({"ctrl"}) if self._crouch_mode_active else frozenset()

    def release_inputs(self, *, force: bool = False) -> None:
        """Release shared input state at action/lifecycle boundaries.

        Persistent crouch survives per-action releases so the mode holds
        across actions and batches until ``uncrouch``. ``force=True``
        releases everything and clears the mode, for hard lifecycle
        boundaries such as death or run teardown.
        """
        keep = self.persistent_input_keys() if not force else frozenset()
        try:
            self.input_controller.release_all(exclude=keep)
        finally:
            if force:
                self._crouch_mode_active = False

    def release_all_inputs(self) -> None:
        """Hard lifecycle release: drops persistent crouch along with the rest."""
        self.release_inputs(force=True)

    def resolve_bbox_label(self, bbox_label: int, **kwargs) -> EntityRef:
        """Resolve a label in the last complete observation snapshot."""
        return self.perception.resolve_bbox_label(bbox_label, **kwargs)

    def bind_visible_frame_ids(self, snapshot_id: str, frame_ids: list[int]) -> None:
        self.perception.bind_visible_frame_ids(snapshot_id, frame_ids)

    def resolve_frame_id(self, obj_frame_id: int) -> EntityRef:
        return self.perception.resolve_frame_id(obj_frame_id)

    def bind_visible_object_ids(self, snapshot_id: str, object_ids: dict[str, int]) -> None:
        self.perception.bind_visible_object_ids(snapshot_id, object_ids)

    def resolve_object_id(self, obj_global_id: str) -> EntityRef:
        return self.perception.resolve_object_id(obj_global_id)

    def _resolve_entity_argument(
        self,
        entity_info: EntityRef | Mapping[str, Any] | None,
        bbox_label: int | None,
        *,
        parameter_name: str,
        expected_prop_classes: Sequence[str] | None = None,
    ) -> EntityRef:
        if entity_info is not None and bbox_label is not None:
            raise ValueError(
                f"provide either {parameter_name} or bbox_label, not both"
            )
        if bbox_label is not None:
            return self.resolve_bbox_label(
                bbox_label,
                expected_prop_classes=expected_prop_classes,
            )
        if entity_info is None:
            raise ValueError(f"{parameter_name} or bbox_label is required")
        return EntityRef.from_value(entity_info, parameter_name=parameter_name)

    def _ensure_vscript_api(self) -> None:
        for script_name in (
            "pbench/core",
            "pbench/lib/source_entity",
            "pbench/third_party/ppmod",
            "pbench/player/player",
            "pbench/player/player_view",
            "pbench/lib/visibility",
            "pbench/control/api",
        ):
            execution_command(self.console, f"script_execute {script_name}")
        execution_command(self.console,
            'script if (!("Portal" in PBench)) IncludeScript("pbench/device/portal")',
            timeout=1.0,
        )
        # This is idempotent: it reuses a valid player-view tracker and creates
        # one only after a map/player change has invalidated the old tracker.
        try:
            execution_command(self.console,
                "script PBench.PlayerView.Ensure()",
                timeout=1.0,
            )
        except TimeoutError:
            self._wait_for_player_view_ready()

    def _wait_for_player_view_ready(
        self, timeout_s: float = 5.0, *, deadline: float | None = None,
    ) -> None:
        # A map reset may have invalidated the old tracker while this Python
        # controller stayed alive. Ensure is idempotent, so it is safe to call
        # before every wait without accumulating game entities.
        deadline = min(time.monotonic() + timeout_s,
                       deadline if deadline is not None else math.inf)

        def query(command: str) -> str:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("player view readiness deadline exhausted")
            return execution_command(self.console, command, timeout=min(1.0, remaining))

        ensured = False
        ensure_attempts = 0
        last_error = None
        # A timed-out Ensure may already have executed. Probe readiness before
        # resending this idempotent command; all retries share the same deadline.
        for _ in range(50):
            if time.monotonic() >= deadline:
                break
            if not ensured and ensure_attempts < 3:
                ensure_attempts += 1
                try:
                    query("script PBench.PlayerView.Ensure()")
                    ensured = True
                except TimeoutError as exc:
                    last_error = exc
                    self._debug(f"player-view Ensure delayed (attempt {ensure_attempts}): {exc}")
            try:
                output = query(
                    'script printl(PBench.PlayerView.IsReady() ? "1" : "0")'
                )
                if output.strip() == "1" and time.monotonic() < deadline:
                    return
            except TimeoutError as exc:
                last_error = exc
            execution_sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        raise TimeoutError("player view was not ready before its deadline/retry limit") from last_error

    def _extract_json(self, output: str) -> dict[str, Any]:
        start = output.find("{")
        end = output.rfind("}")
        if start < 0 or end < start:
            # Raw console output can echo engine text (error dumps, geometry
            # payloads); it must not ride into agent-visible exception text.
            self._debug(f"console output carried no JSON object: {output!r}")
            raise RuntimeError("no JSON object in console output")
        return json.loads(output[start : end + 1])

    @staticmethod
    def _sleep_until_next_tick(tick_start: float, tick_hz: float) -> None:
        delay = max(0.0, (1.0 / tick_hz) - (time.monotonic() - tick_start))
        if delay > 0:
            execution_sleep(delay)

    @staticmethod
    def _debug(message: str) -> None:
        """Print game control progress for live debugging."""
        print(f"[GameController] {message}", flush=True)

    @staticmethod
    def _wait_after_instant_action(
        config: ControlConfig,
        delay_s: float | None = None,
    ) -> None:
        """Wait after a completed instantaneous input before returning."""
        delay = config.instant_action_post_delay_s if delay_s is None else delay_s
        if not math.isfinite(delay) or delay < 0.0:
            raise ValueError(
                "instant action post delay must be finite and non-negative"
            )
        if delay > 0.0:
            execution_sleep(delay)

    def crouch(self) -> ControlResult:
        """Hold Ctrl until :meth:`uncrouch` is called.

        Crouch is the one persistent input state: the per-action release
        keeps Ctrl held, so the mode survives across actions, decision
        batches, and paused waits until ``uncrouch`` (or a forced
        lifecycle release such as death) releases it. Calling this method
        again while already crouching is a no-op.
        """
        if self._crouch_mode_active:
            return ControlResult(True, "crouch mode is already active")
        self.input_controller.start_duck()
        self._crouch_mode_active = True
        return ControlResult(True, "entered crouch mode")

    def uncrouch(self) -> ControlResult:
        """Release Ctrl to leave crouch mode.

        Calling this method while crouch mode is inactive is a no-op.
        """
        if not self._crouch_mode_active:
            return ControlResult(True, "crouch mode is already inactive")
        self.input_controller.end_duck()
        self._crouch_mode_active = False
        return ControlResult(True, "exited crouch mode")

    # Bind related implementations without hiding their signatures or overrides.
    read_pose = world_queries.read_pose

    get_center = world_queries.get_center

    world_point_from_image_point = world_queries.world_point_from_image_point
    movement_target_from_image_point = world_queries.movement_target_from_image_point
    get_door_navigation = world_queries.get_door_navigation
    # Core entity-target backend; the grounded traverse_door skill resolves labels.
    traverse_door_target = door.traverse_door_target

    get_held_entity = world_queries.get_held_entity

    get_door_player_passed = world_queries.get_door_player_passed

    level_view = view.level_view

    look_up = view.look_up

    look_down = view.look_down

    face_point = view.face_point

    aim_at_entity = view.aim_at_entity

    turn = view.turn

    _aim_angles = view.aim_angles

    aim_at = view.aim_at

    aim_at_image_point = view.aim_at_image_point

    _tap_movement_keys = movement._tap_movement_keys

    wait = movement.wait

    move_to = movement.move_to

    # Internal action backend; deliberately absent from the agent action catalog.
    align_pose = movement.align_pose

    def find_visible_instance_entities(
        self,
        image_size: Sequence[int],
        *,
        max_distance: float = 4096.0,
        classnames: Sequence[str] | None = None,
        visibility_mode: InstanceVisibilityMode = "all_corners",
    ) -> tuple[InstanceRef, ...]:
        """Return supported entities with at least one visible OBB corner.

        With ``classnames=None`` (the default), every supported device
        classname except ``player`` is considered, including portals. Pass a
        tuple/list such as ``("prop_floor_button",)`` to query only those
        supported classes; pass ``("player",)`` to request the player
        explicitly. An entity is emitted when at least one of its eight
        oriented bbox corners has a direct, non-occluded ray from the player
        eye. Corners outside the camera frustum are not ray-traced. For
        ``classnames=None``, the default classes are queried in small,
        independent VScript batches and their results are merged; this prevents
        dense maps from exhausting Source's single-script execution budget. An
        explicit ``classnames`` sequence is sent as one batch. The result only
        contains identity; call :meth:`project_instance_bbox` for geometry.
        ``visibility_mode="nearest_corner"`` checks only the bbox corner
        nearest to the player eye after the same frustum/raytrace tests.
        """
        return self.perception.find_visible_instance_entities(
            image_size, max_distance=max_distance, classnames=classnames, visibility_mode=visibility_mode
        )

    def get_perception(
        self, image_size: Sequence[int], *, max_distance: float = 4096.0,
        classnames: Sequence[str] | None = None,
        visibility_mode: InstanceVisibilityMode = "all_corners", batch_size: int = 8,
        include_volumes: bool = False,
        include_layout: bool = False,
    ) -> dict[str, Any]:
        """Observe visible entities, 2D/3D boxes and head pose without map YAML.

        Volume and layout annotation are scene-registry features; passing
        ``include_volumes=True`` or ``include_layout=True`` here raises.
        """
        return self._get_observation_segmentation(
            image_size, scene=False, max_distance=max_distance, classnames=classnames,
            visibility_mode=visibility_mode, batch_size=batch_size,
            include_volumes=include_volumes,
            include_layout=include_layout,
        )

    def get_scene_perception(
        self, image_size: Sequence[int], *, max_distance: float = PERCEPTION_MAX_DISTANCE,
        classnames: Sequence[str] | None = None,
        visibility_mode: InstanceVisibilityMode = "all_corners", batch_size: int = 8,
        include_volumes: bool = False,
        include_layout: bool = False,
    ) -> dict[str, Any]:
        """Observe visible scene entities, 2D/3D boxes and head pose.

        Reuse registered static OBBs and discover volatile classes each call.
        Requires init_pbench. Moving assets retain handles but refresh geometry.
        Portals use Portal's tracked handles. Registered ``pbench_plane``
        surfaces are projected as thin boxes. With ``include_volumes=True``
        every registered ``pbench_volume`` milestone region is projected as a
        synthetic box alongside them; volumes are an all-or-nothing disclosure,
        never selected per subgoal. With ``include_layout=True``
        the snapshot additionally carries ``layout_3d``: one compact world box
        for every snapshot member -- unfiltered by visibility, excluded only
        by spec active_when gating and not by the seen entrance gate -- plus
        the head pose. Both phases use a
        camera/geometry snapshot; callers that need a coherent occlusion scene
        must keep the game paused throughout.
        """
        return self._get_observation_segmentation(
            image_size, scene=True, max_distance=max_distance, classnames=classnames,
            visibility_mode=visibility_mode, batch_size=batch_size,
            include_volumes=include_volumes,
            include_layout=include_layout,
        )

    def _get_observation_segmentation(
        self, image_size, *, scene, max_distance, classnames, visibility_mode, batch_size,
        include_volumes=False, include_layout=False,
    ):
        return self.perception._get_observation_segmentation(
            image_size, scene=scene, max_distance=max_distance, classnames=classnames,
            visibility_mode=visibility_mode, batch_size=batch_size,
            include_volumes=include_volumes,
            include_layout=include_layout,
        )

    def _segmentation_snapshot(
        self,
        image_size: tuple[int, int],
        projections: Sequence[ProjectedInstance],
    ) -> dict[str, Any]:
        return self.perception._segmentation_snapshot(
            image_size, projections
        )

    def project_instance_bbox(
        self,
        image_size: Sequence[int],
        *,
        classname: str,
        targetname: str | None = None,
        entity_index: int | None = None,
    ) -> ProjectedInstance | None:
        """Project one entity selected by an ``InstanceRef`` or YAML identity.

        Supply all three fields from :meth:`find_visible_instance_entities` for
        an exact current-map lookup. For YAML selection, omit ``entity_index`` and
        provide ``classname`` plus ``targetname``.
        """
        return self.perception.project_instance_bbox(
            image_size, classname=classname, targetname=targetname, entity_index=entity_index
        )

    def project_instance_bboxes(
        self,
        image_size: Sequence[int],
        instances: Sequence[InstanceRef],
        *,
        batch_size: int = 2,
    ) -> tuple[ProjectedInstance, ...]:
        """Project ``instances`` in VScript batches of at most ``batch_size``.

        This is the efficient second-stage API for refs returned by
        :meth:`find_visible_instance_entities`. Every batch reads the player
        view once; stale refs are omitted from the returned tuple.
        """
        return self.perception.project_instance_bboxes(
            image_size, instances, batch_size=batch_size
        )

    draw_instance_bboxes = staticmethod(draw_instance_bboxes)

    navigate_to_world_target = movement.navigate_to_world_target
    move_to_image_point = movement.move_to_image_point
    tap_use = interaction.tap_use
    jump = interaction.jump
    fire_portal = interaction.fire_portal
