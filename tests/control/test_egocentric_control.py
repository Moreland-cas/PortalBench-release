"""Tests for the v33 unified atomic interface: resolution, dispatch, budgets."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from pbench.env.benchmark.actions import Action, ActionBatch
from pbench.env.benchmark.boundary import AgentObservationBoundary
from pbench.control import ControlResult
from pbench.control.controller.game import GameController
from pbench.control.common.types import ControlConfig, EntityRef, MovementTarget
from pbench.control.grounded_control import dispatch_grounded
from pbench.control.actions import (
    MAX_ROUND_SECONDS, ResolvedAction, dispatch_egocentric, resolve_round,
)
from pbench.env.benchmark.observation import ObservationConfig


class ResolverController:
    """The controller surface resolve_round and dispatch_egocentric rely on."""

    navigate_to_world_target = GameController.navigate_to_world_target
    tap_use = GameController.tap_use
    fire_portal = GameController.fire_portal

    def __init__(self, *, ray_target=(10.0, 20.0, 30.0), fail_ray=False):
        self.config = ControlConfig()
        self.calls = []
        self.ray_target = ray_target
        self.fail_ray = fail_ray
        self._latest_segmentation = {"objects": [
            {"bbox_label": 7,
             "entity_info": {"targetname": "cube-7", "entity_index": 77,
                             "prop_class": "prop_weighted_cube"}},
        ]}

    def read_pose(self):
        self.calls.append(("read_pose",))
        return SimpleNamespace(
            eye_position=(0.0, 0.0, 64.0),
            eye_angles=(0.0, 0.0),
            raw={"forward": (1.0, 0.0, 0.0),
                 "right": (0.0, -1.0, 0.0),
                 "up": (0.0, 0.0, 1.0)},
        )

    def world_point_from_image_point(self, image_xy):
        self.calls.append(("ray", tuple(image_xy)))
        if self.fail_ray:
            raise RuntimeError("image-point ray cast failed: no surface")
        return self.ray_target

    def movement_target_from_image_point(self, image_xy):
        return MovementTarget(self.world_point_from_image_point(image_xy))

    def get_held_entity(self):
        return None

    def resolve_frame_id(self, obj_frame_id):
        return self.resolve_bbox_label(obj_frame_id)

    def resolve_bbox_label(self, bbox_label, **_kwargs):
        self.calls.append(("resolve", bbox_label))
        for item in self._latest_segmentation["objects"]:
            if item["bbox_label"] == bbox_label:
                info = item["entity_info"]
                return EntityRef(info["targetname"], info["entity_index"])
        raise ValueError(f"bbox_label {bbox_label} is not present")

    def aim_at(self, point, *, config=None):
        self.calls.append(("aim_at", tuple(point)))
        return ControlResult(True, "view aligned")

    def face_point(self, point, *, config=None):
        self.calls.append(("face_point", tuple(point)))
        return ControlResult(True, "facing target")

    def level_view(self, *, config=None):
        self.calls.append(("level_view",))
        return ControlResult(True, "leveled pitch")

    def move_to(self, point, *, terminal_condition, stop_on_arrival=False, timeout_s=None,
                config=None):
        self.calls.append(("move_to", tuple(point), terminal_condition))
        return ControlResult(True, "target region reached", 5.0)

    def aim_at_entity(self, entity_info=None, *, bbox_label=None, config=None):
        self.calls.append(("aim_at_entity", entity_info.targetname,
                           entity_info.entity_index))
        return ControlResult(True, "facing entity center at level pitch")

    def turn(self, direction, degrees):
        self.calls.append(("turn", direction, degrees))
        return ControlResult(True, "turned")

    def look_up(self):
        self.calls.append(("look_up",))
        return ControlResult(True, "looking up")

    def look_down(self):
        self.calls.append(("look_down",))
        return ControlResult(True, "looking down")

    def wait(self, seconds):
        self.calls.append(("wait", seconds))
        return ControlResult(True, "waited")


def _actions(*pairs):
    return [Action(name, dict(arguments)) for name, arguments in pairs]


def test_resolve_round_freezes_observation_frame_arguments():
    controller = ResolverController()
    actions = _actions(
        ("aim_at_image_point", {"image_xy": [0.5, 0.5]}),
        ("move_to_image_point", {"image_xy": [0.25, 0.75]}),
        ("aim_at_entity", {"obj_frame_id": 7}),
    )
    plans = resolve_round(actions, controller)

    # Everything resolved up front, against the decision frame only.
    assert [call[0] for call in controller.calls] == [
        "ray", "ray", "resolve"]
    assert plans[0].world_target is not None
    assert tuple(plans[1].world_target) == (10.0, 20.0, 30.0)
    assert plans[2].entity == EntityRef("cube-7", 77)

    # Execution uses the resolved targets, never a second ray cast.
    controller.calls.clear()
    for action, plan in zip(actions, plans):
        result = dispatch_grounded(action, controller, resolved=plan)
        assert result.ok
    assert [call[0] for call in controller.calls] == [
        "aim_at", "level_view", "move_to", "level_view", "aim_at_entity"]
    # Both aim and navigation freeze real scene hits.
    aim_target = controller.calls[0][1]
    assert aim_target == pytest.approx((10.0, 20.0, 30.0), abs=1e-6)
    assert controller.calls[2][1] == (10.0, 20.0, 30.0)



def test_move_then_aim_keeps_the_decision_image_hit_after_view_changes():
    controller = ResolverController()
    actions = _actions(
        ("move_to_image_point", {"image_xy": [0.25, 0.75]}),
        ("aim_at_image_point", {"image_xy": [0.5, 0.5]}),
    )
    plans = resolve_round(actions, controller)
    assert [call[0] for call in controller.calls] == ["ray", "ray"]
    original_hit = plans[1].world_target
    assert dispatch_grounded(actions[0], controller, resolved=plans[0]).ok
    # The same pixel would now hit another surface. Executing aim must never
    # query that new view, even though movement has already completed.
    controller.ray_target = (900.0, 800.0, 700.0)
    controller.calls.clear()
    assert dispatch_grounded(actions[1], controller, resolved=plans[1]).ok
    assert controller.calls == [("aim_at", original_hit)]


def test_resolve_round_stops_at_the_first_unresolvable_action():
    controller = ResolverController(fail_ray=True)
    actions = _actions(
        ("wait", {"seconds": 0.1}),
        ("move_to_image_point", {"image_xy": [0.5, 0.5]}),
        ("turn", {"direction": "left", "degrees": 5}),
    )
    plans = resolve_round(actions, controller)

    assert not isinstance(plans[0], ControlResult)
    assert isinstance(plans[1], ControlResult) and plans[1].rejected
    assert "ray cast failed" in plans[1].reason
    assert isinstance(plans[2], ControlResult) and plans[2].rejected


def test_resolve_round_freezes_the_extended_portal_shot_camera_ray():
    controller = ResolverController()
    actions = _actions(
        ("fire_portal_at",
         {"image_xy": [0.5, 0.5], "portal_color": "blue"}),
    )

    plans = resolve_round(actions, controller)

    # The scene hit is frozen once, just like aim_at.
    assert [call[0] for call in controller.calls] == ["ray"]
    assert plans[0].world_target == pytest.approx(
        (10.0, 20.0, 30.0), abs=1e-6)


def test_hold_dispatches_one_segment_through_the_low_level_controller():
    controller = ResolverController()
    sent = []

    def fake_execute(sequence, *, remaining_seconds=None, should_abort=None):
        sent.append((tuple(sequence.segments[0].keys),
                     sequence.segments[0].seconds))
        return SimpleNamespace(ok=True, reason="input sequence completed")

    action = Action("move_for_duration", {"keys": ["w", "space"], "seconds": 1.5})
    result = dispatch_egocentric(
        ResolvedAction(action),
        controller, SimpleNamespace(execute=fake_execute),
    )
    assert result.ok and result.reason == "input sequence completed"
    assert sent == [(("space", "w"), 1.5)]


def test_single_tap_atoms_send_exactly_one_input():
    controller = ResolverController()
    taps = []
    controller.input_controller = SimpleNamespace(
        interact=lambda: taps.append("e"),
        shoot_left=lambda: taps.append("left"),
        shoot_right=lambda: taps.append("right"),
    )
    controller._wait_after_instant_action = staticmethod(lambda *a, **k: None)

    def run(name, arguments=None):
        action = Action(name, arguments or {})
        return dispatch_egocentric(ResolvedAction(action), controller, None)

    assert run("press_button").ok
    assert run("pick_up").ok
    controller.get_held_entity = lambda: (EntityRef("held", 1), "prop_weighted_cube")
    assert run("drop").ok
    controller.get_held_entity = lambda: None
    assert run("fire_portal", {"portal_color": "blue"}).ok
    assert run("fire_portal", {"portal_color": "orange"}).ok
    assert taps == ["e", "e", "e", "left", "right"]


def test_jump_tap_dispatches_one_space_input():
    from types import MethodType
    controller = ResolverController()
    taps = []
    controller.input_controller = SimpleNamespace(jump=lambda: taps.append("space"))
    controller._wait_after_instant_action = staticmethod(lambda *a, **k: None)
    controller.jump = MethodType(GameController.jump, controller)
    result = dispatch_egocentric(ResolvedAction(Action("jump")), controller, None)
    assert result.ok and taps == ["space"]


@pytest.mark.parametrize("keys", [
    ["w"], ["a"], ["s"], ["d"],
    ["w", "a"], ["w", "d"], ["s", "a"], ["s", "d"],
    ["a", "w"],  # order within a valid combination is free
    ["wa"], ["wd"], ["sa"], ["sd"],  # combo spellings expand to two keys
])
def test_hold_accepts_directions_and_forward_diagonals(keys):
    Action("move_for_duration", {"keys": keys, "seconds": 1.0}).validate()


def test_hold_expands_combo_items_to_sorted_single_keys():
    action = Action("move_for_duration", {"keys": ["wd"], "seconds": 1.0})
    action.validate()
    assert action.arguments["keys"] == ["d", "w"]
    # Validation is idempotent over the canonicalized arguments.
    action.validate()
    assert action.arguments["keys"] == ["d", "w"]


@pytest.mark.parametrize("keys", [
    [], ["space"], ["ctrl"], ["e"],
    ["w", "s"], ["a", "d"],            # opposite pairs cancel out
    ["w", "a", "d"], ["w", "a", "s"],  # triples
    ["wa", "s"], ["wd", "wa"],         # combos expanding to invalid sets
])
def test_hold_rejects_every_other_key_combination(keys):
    # Non-WASD keys fail the schema enum; bad WASD sets fail the combo rule.
    with pytest.raises(ValueError, match="move_for_duration keys|not one of"):
        Action("move_for_duration", {"keys": keys, "seconds": 1.0}).validate()


def test_look_extremes_dispatch_to_absolute_pitch_targets(monkeypatch):
    from types import MethodType
    controller = ResolverController()
    controller.look_up = MethodType(GameController.look_up, controller)
    controller.look_down = MethodType(GameController.look_down, controller)
    controller._aim_angles = lambda yaw, pitch, **kw: (controller.calls.append(("angles", yaw, pitch)) or ControlResult(True))
    assert dispatch_egocentric(ResolvedAction(Action("look_up")), controller, None).ok
    assert dispatch_egocentric(ResolvedAction(Action("look_down")), controller, None).ok
    assert controller.calls == [("angles", None, -89.0), ("angles", None, 89.0)]


@pytest.mark.parametrize("name,args", [
    ("throw", {"direction": "left"}),
    ("move_towards_for_duration", {"point": [0, 0, 0], "duration_s": 1}),
    ("pickup_cube", {"bbox_label": 1}),
    ("pickup_turret", {"bbox_label": 1}),
    ("kill_picked_turret", {}),
])
def test_removed_actions_are_rejected_in_both_catalogs(name, args):
    for grounded in (False, True):
        with pytest.raises(ValueError, match="unsupported action"):
            Action(name, args).validate(allow_grounded=grounded)


def test_over_declared_rounds_validate_and_stop_at_execution_time(tmp_path):
    """The fifteen-second cap is enforced while executing, not by validation."""
    batch = ActionBatch.from_value({"actions": [
        {"name": "move_for_duration", "arguments": {"keys": ["w"], "seconds": 8.0}},
        {"name": "move_for_duration", "arguments": {"keys": ["w"], "seconds": 8.0}},
        {"name": "turn", "arguments": {"direction": "right", "degrees": 5}},
    ]})
    assert batch.validate() is batch
    assert MAX_ROUND_SECONDS == 15.0

    from tests.support.experiment import Runtime, Clock, AgentEnvironment, Controller, make_config
    from pbench.experiments.runner import ExpRunner

    runtime, clock = Runtime(), Clock()
    seen = []

    class RecordingEnvironment(AgentEnvironment):
        def step(self, action, *, remaining_seconds=None, resolved=None):
            seen.append((action.name, remaining_seconds))
            self.clock.now += 1.0
            self.step_count += 1
            return ControlResult(True, "done")

    runtime.controller = Controller(runtime.events)
    run = ExpRunner(runtime, make_config(tmp_path), agent=lambda _: batch,
                        monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        RecordingEnvironment(runtime, config, executor, clock))
    run.start()
    run.infer_action()
    obs = run.execute_pending_action()

    # Both holds ran, the second with only the unspent slice of the budget;
    # the turn never started and is reported as skipped.
    assert [name for name, _ in seen] == ["move_for_duration", "move_for_duration"]
    assert seen[1][1] == pytest.approx(7.0)
    statuses = [record["execution"]["status"]
                for record in obs.last_actions]
    assert statuses == ["completed", "completed", "skipped"]
    assert "timed-input budget" in obs.last_actions[2]["execution"]["detail"]


def _boxes_raw():
    return {
        "obs_id": "frame-1", "image_size": [12, 8],
        "head_pose": {"position": [10, 20, 64], "forward": [1, 0, 0],
                      "up": [0, 0, 1]},
        "player_velocity": [0, 0, 0],
        "horizontal_fov_degrees": 106.260205,
        "vertical_fov_degrees": 83.267079,
        "objects": [
            {"bbox_label": 1,
             "entity_info": {"targetname": "cube-1", "entity_index": 42,
                             "prop_class": "prop_weighted_cube",
                             "semantic_class": "weighted_cube"},
             "bbox_2d": [0.1, 0.2, 0.4, 0.5],
             "bbox_3d": {"center": [100, 20, 30],
                         "half_axes": [[10, 0, 0], [0, 10, 0], [0, 0, 10]]},
             "segments": []},
        ],
    }


def _prepare(config):
    boundary = AgentObservationBoundary(config)
    from pbench.env.benchmark.observation import AgentObservation
    obs = AgentObservation(
        image=np.zeros((8, 12, 3), dtype=np.uint8), agent_step=0, env_step=0,
        elapsed_seconds=0.0, remaining_seconds=600.0,
        segmentation=_boxes_raw(),
    )
    return boundary.prepare(obs)


def test_geometry_3d_gates_head_pose_and_bbox_3d():
    flat = _prepare(ObservationConfig(perception=True)).segmentation
    deep = _prepare(
        ObservationConfig(perception=True, geometry_3d=True)).segmentation

    # 2D-only perception: labels, colors, classes, and 2D boxes stay; the
    # 3-D engine geometry is withheld.
    assert flat["head_pose"] is None
    assert "bbox_3d" not in flat["objects"][0]
    assert flat["objects"][0]["bbox_2d"] == [0.1, 0.2, 0.4, 0.5]
    assert flat["horizontal_fov_degrees"] == pytest.approx(106.260205)

    assert deep["head_pose"]["position"] == [10, 20, 64]
    assert deep["objects"][0]["bbox_3d"]["center"] == [100, 20, 30]


def test_geometry_3d_requires_perception_and_gates_3d_render_mode():
    with pytest.raises(ValueError, match="geometry_3d requires perception"):
        ObservationConfig(geometry_3d=True).validate_agent_policy()
    with pytest.raises(ValueError, match="3d draws 3-D geometry"):
        ObservationConfig(perception=True, bbox_render_mode="3d"
                          ).validate_agent_policy()
    (ObservationConfig(perception=True, geometry_3d=True,
                       bbox_render_mode="3d").validate_agent_policy())


class StairClimbController:
    """The controller surface climb_stairs relies on."""

    def __init__(self, corners, *, classname="func_door",
                 targetname="stairs11-stair_ramp_door", player=None,
                 stop_positions=(), move_results=()):
        self.config = ControlConfig()
        self.corners = corners
        self.classname = classname
        self.targetname = targetname
        self.player = tuple(player) if player is not None else (0.0, 0.0, 0.0)
        self.calls = []
        self.stop_positions = iter(stop_positions)
        self.move_results = iter(move_results)

    def read_pose(self):
        return SimpleNamespace(origin=self.player, eye_position=self.player)

    def _resolve_entity_argument(self, entity_info, bbox_label, *,
                                 parameter_name, expected_prop_classes):
        assert expected_prop_classes == ("func_door",)
        return EntityRef(targetname=self.targetname, entity_index=216)

    def get_entity_classname(self, stair):
        return self.classname

    def get_world_bbox_corners(self, stair):
        return self.corners

    def move_to(self, point, *, terminal_condition, config=None, stop_on_arrival=False):
        self.calls.append(("move_to", tuple(point), terminal_condition))
        result = next(self.move_results, ControlResult(True, "reached", 2.0))
        if result.ok:
            self.player = tuple(next(self.stop_positions, point))
            assert terminal_condition(self.read_pose())
        return result

    def face_point(self, point, *, config=None):
        self.calls.append(("face_point", tuple(point)))
        return ControlResult(True, "faced")

    def level_view(self, *, config=None):
        self.calls.append(("level_view",))
        return ControlResult(True, "leveled")


@pytest.mark.parametrize("side", [-1, 1])
def test_climb_stairs_enters_from_original_side_point_then_inset(side):
    from itertools import product

    from pbench.control.grounded_control.movement import (
        _STAIR_APRON_DEPTH_UNITS, _STAIR_TARGET_INSET_UNITS, climb_stairs,
    )

    # Picker output of a real puzzle-maker stair: identity entity angles, so
    # the local +X climb axis is world +X and the run spans the corner order.
    corners = [
        (x, y, z)
        for x, y, z in product(
            (102.596, 389.0), (639.0, 769.0), (-1.33334, 133.0))
    ]
    # A move_to can stop within the 48-unit A tolerance while still outside
    # the width. The next leg aims into the inset, stopping on strip entry.
    apron_mid_x = 102.596 - _STAIR_APRON_DEPTH_UNITS * 0.5
    controller = StairClimbController(
        corners, player=(200.0, 704.0 + side * 160.0, 0.0),
        stop_positions=[(apron_mid_x, 704.0 + side * 90.0, 0.0),
                        (apron_mid_x, 704.0 + side * 64.0, 0.0)],
    )
    result = climb_stairs(controller, bbox_label=3)

    assert result.ok
    assert [call[0] for call in controller.calls] == [
        "level_view", "move_to", "move_to", "move_to", "level_view",
    ]
    side_point = controller.calls[1][1]
    entry_point = controller.calls[2][1]
    top = controller.calls[3][1]
    # Apron midline sits one half apron depth before the base face, at the
    # stair's base height.
    assert side_point[0] == pytest.approx(apron_mid_x, abs=0.01)
    assert side_point[1] == pytest.approx(704.0 + side * 65.0, abs=0.01)
    assert side_point[2] == pytest.approx(-1.33334, abs=0.01)
    assert entry_point[0] == pytest.approx(apron_mid_x, abs=0.01)
    assert entry_point[1] == pytest.approx(
        704.0 + side * (65.0 - _STAIR_TARGET_INSET_UNITS), abs=0.01)
    assert entry_point[2] == pytest.approx(side_point[2])
    assert top[0] == pytest.approx(453.0, abs=0.01)
    assert top[1] == pytest.approx(704.0)
    assert callable(controller.calls[1][2])
    assert callable(controller.calls[2][2])
    assert controller.calls[3][2].tolerance == 48.0

    # Acceptance is the full width strip, independent of local X and Z.
    strip = controller.calls[2][2]

    def pose_at(x, y):
        return SimpleNamespace(origin=(x, y, 0.0))

    assert strip(pose_at(-1000.0, 704.0))
    assert strip(pose_at(100.0, 639.0))
    assert strip(pose_at(150.0, 704.0))
    assert strip(pose_at(1000.0, 769.0))
    assert not strip(pose_at(50.0, 638.99))
    assert not strip(pose_at(150.0, 769.01))


@pytest.mark.parametrize("along", [-1200.0, -200.0, -100.0, 0.0, 130.0, 199.0])
@pytest.mark.parametrize("lateral", [-65.0, -64.0, 0.0, 64.0, 65.0])
def test_climb_stairs_width_strip_skips_all_intermediate_stops(along, lateral):
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    # Real yaw=90 stair: local X=world +Y, local Y=world -X.
    corners = [(64.0 - y, 638.0 + x, 66.0 + z)
               for x, y, z in product((-151.404, 135.0), (-65.0, 65.0),
                                       (-67.3333, 67.0))]
    controller = StairClimbController(
        corners, player=(64.0 - lateral, 638.0 + along, 400.0))
    assert climb_stairs(controller, bbox_label=3).ok
    assert [call[0] for call in controller.calls] == ["level_view", "move_to", "level_view"]
    assert controller.calls[1][1] == pytest.approx((64.0, 837.0, 65.83335))


def test_climb_stairs_keeps_forward_held_across_apron_and_steps(
        fake_control, monkeypatch):
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    controller = StairClimbController(
        list(product((0.0, 300.0), (-65.0, 65.0), (0.0, 134.0))))
    controller.input_controller = fake_control
    controller.move_to = GameController.move_to.__get__(controller)
    controller._tap_movement_keys = lambda *a, **kw: pytest.fail(
        "no intermediate precision taps are needed on this route")
    # First sample chooses the direct branch. Subsequent samples drive the
    # real walker from far ahead of the apron, through the steps to arrival.
    positions = iter([(-300, 0, 0), (-300, 0, 0), (-50, 0, 0),
                      (100, 0, 67), (280, 0, 125), (350, 0, 134)])

    def read_pose(**_kwargs):
        point = next(positions)
        return SimpleNamespace(origin=point, eye_position=point,
                               eye_angles=(0.0, 0.0, 0.0), velocity=(0, 0, 0))

    controller.read_pose = read_pose
    monkeypatch.setattr("pbench.control.controller.movement.time.sleep", lambda _: None)
    assert climb_stairs(controller, bbox_label=3).ok
    assert [call[0] for call in fake_control.calls] == [
        "start_moving_w", "end_moving_w"]
    assert controller.calls == [("level_view",), ("level_view",)]


@pytest.mark.parametrize("side", [-1, 1])
def test_climb_stairs_skips_inset_leg_when_side_approach_enters_strip(side):
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    corners = list(product((0.0, 300.0), (-65.0, 65.0), (0.0, 134.0)))
    controller = StairClimbController(
        corners, player=(150.0, side * 65.01, 0.0),
        stop_positions=[(-70.0, side * 64.0, 0.0)])
    assert climb_stairs(controller, bbox_label=3).ok
    assert [call[0] for call in controller.calls] == [
        "level_view", "move_to", "move_to", "level_view"]
    assert controller.calls[1][1] == pytest.approx((-51.0, side * 65.0, 0.0))
    assert controller.calls[2][1] == pytest.approx((364.0, 0.0, 67.0))


@pytest.mark.parametrize("failed_leg", [0, 1, 2])
def test_climb_stairs_stops_on_failed_movement(failed_leg):
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    corners = list(product((0.0, 300.0), (-65.0, 65.0), (0.0, 134.0)))
    controller = StairClimbController(
        corners, player=(150.0, -160.0, 0.0),
        stop_positions=[(-51.0, -90.0, 0.0), (-51.0, -64.0, 0.0)],
        move_results=[ControlResult(True, "reached")] * failed_leg
                     + [ControlResult(False, "blocked", 17.0)],
    )
    result = climb_stairs(controller, bbox_label=3)
    assert not result.ok
    assert "blocked" in result.reason
    assert result.final_distance == 17.0
    assert len(controller.calls) == failed_leg + 2
    assert all(call[0] == "move_to" for call in controller.calls[1:])


def test_climb_stairs_recovers_the_signed_long_axis_from_rotated_obb():
    from itertools import product

    from pbench.control.grounded_control.movement import (
        _STAIR_APRON_DEPTH_UNITS, climb_stairs,
    )

    center = (100.0, -25.0, 50.0)
    u, v, w = (0.8, 0.0, 0.6), (0.0, 1.0, 0.0), (-0.6, 0.0, 0.8)
    half = (150.0, 65.0, 67.0)
    corners = [
        tuple(
            center[i] + sx * half[0] * u[i] + sy * half[1] * v[i]
            + sz * half[2] * w[i]
            for i in range(3)
        )
        for sx, sy, sz in product((-1, 1), (-1, 1), (-1, 1))
    ]
    # The player sits on the local -Y side, so the side point carries the
    # -half-width lateral offset as well.
    controller = StairClimbController(
        corners, player=(100.0, -125.0, 50.0))
    result = climb_stairs(controller, bbox_label=1)

    assert result.ok
    side_point = controller.calls[1][1]
    top = controller.calls[2][1]
    apron_mid = -(150.0 + _STAIR_APRON_DEPTH_UNITS * 0.5)
    assert side_point == pytest.approx(
        [center[i] + apron_mid * u[i] - 65.0 * v[i] - 67.0 * w[i]
         for i in range(3)], abs=1e-6)
    assert top == pytest.approx(
        [center[i] + (150.0 + 64.0) * u[i] for i in range(3)], abs=1e-6)


def test_climb_stairs_initial_level_failure_prevents_movement():
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    controller = StairClimbController(
        list(product((0.0, 300.0), (-65.0, 65.0), (0.0, 134.0))))
    controller.level_view = lambda **kw: ControlResult(False, "view blocked")
    controller.move_to = lambda *a, **kw: pytest.fail("must not move")
    result = climb_stairs(controller, bbox_label=3)
    assert not result.ok
    assert "initial level_view failed: view blocked" in result.reason
    assert controller.calls == []


def test_climb_stairs_rejects_entities_that_are_not_stairs():
    from itertools import product

    from pbench.control.grounded_control.movement import climb_stairs

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 100.0), (-10.0, 10.0), (0.0, 40.0))
    ]
    wrong_class = StairClimbController(corners, classname="prop_door_rotating")
    assert not climb_stairs(wrong_class, bbox_label=3).ok
    wrong_name = StairClimbController(corners, targetname="lift42-door")
    assert not climb_stairs(wrong_name, bbox_label=3).ok


def test_climb_stairs_dispatches_the_frozen_label_entity():
    from itertools import product

    from pbench.control.grounded_control import dispatch_grounded

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 100.0), (-10.0, 10.0), (0.0, 40.0))
    ]
    action = Action("climb_stairs", {"obj_frame_id": 7})

    frozen = StairClimbController(corners)
    seen = {}
    frozen.climb_stairs = lambda **kwargs: (seen.update(kwargs)
                                            or ControlResult(True, "climbed"))
    result = dispatch_grounded(
        action, frozen,
        resolved=ResolvedAction(
            action=action,
            entity=EntityRef(targetname="stairs2-stair_ramp_door",
                             entity_index=9),
        ),
    )
    assert result.ok
    assert seen == {"stair_info": EntityRef(
        targetname="stairs2-stair_ramp_door", entity_index=9)}

    by_label = StairClimbController(corners)
    by_label.resolve_frame_id = lambda pid: EntityRef(targetname="stairs2-stair_ramp_door", entity_index=9)
    seen.clear()
    by_label.climb_stairs = lambda **kwargs: (seen.update(kwargs)
                                              or ControlResult(True, "climbed"))
    assert dispatch_grounded(action, by_label).ok
    assert seen == {"stair_info": EntityRef(targetname="stairs2-stair_ramp_door", entity_index=9)}


class DoorCrossController:
    def __init__(self, corners):
        self.corners = corners


def test_traverse_door_dispatches_the_frozen_label_entity():
    from itertools import product

    from pbench.control.grounded_control import dispatch_grounded

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 32.0), (-10.0, 10.0), (0.0, 96.0))
    ]
    action = Action("traverse_door", {"obj_frame_id": 5})

    frozen = DoorCrossController(corners)
    frozen.config = ControlConfig()
    seen = {}
    frozen.traverse_door = lambda **kwargs: (seen.update(kwargs)
                                               or ControlResult(True, "crossed"))
    result = dispatch_grounded(
        action, frozen,
        resolved=ResolvedAction(
            action=action,
            entity=EntityRef(targetname="exit_door_1", entity_index=12),
        ),
    )
    assert result.ok
    assert seen == {"door_info": EntityRef(
        targetname="exit_door_1", entity_index=12), "timeout_s": 10.0}

    by_label = DoorCrossController(corners)
    by_label.resolve_frame_id = lambda pid: EntityRef(targetname="exit_door_1", entity_index=12)
    by_label.config = ControlConfig()
    seen.clear()
    by_label.traverse_door = lambda **kwargs: (seen.update(kwargs)
                                                 or ControlResult(True, "crossed"))
    assert dispatch_grounded(action, by_label).ok
    assert seen == {"door_info": EntityRef(targetname="exit_door_1", entity_index=12), "timeout_s": 10.0}


class FaithPlateController:
    """The controller surface step_on_faith_plate relies on."""

    def __init__(self, *, classname="trigger_catapult",
                 center=(500.0, 500.0, 32.0), move_ok=True,
                 move_distance=3.0, pose_origin=(500.0, 600.0, 0.0)):
        self.config = ControlConfig()
        self.classname = classname
        self.center = center
        self.move_ok = move_ok
        self.move_distance = move_distance
        self.pose_origin = tuple(pose_origin)
        self.calls = []

    def read_pose(self):
        return SimpleNamespace(
            origin=self.pose_origin, eye_position=self.pose_origin)

    def face_point(self, point, *, config=None):
        self.calls.append(("face_point", tuple(point)))
        return ControlResult(True, "faced")

    def _hold_movement_key(self, key, duration_s):
        self.calls.append(("move_for_duration", key, duration_s))

    def _resolve_entity_argument(self, entity_info, bbox_label, *,
                                 parameter_name, expected_prop_classes):
        assert expected_prop_classes == ("trigger_catapult",)
        return EntityRef(targetname="faith_plate_1", entity_index=5)

    def get_entity_classname(self, plate):
        return self.classname

    def get_center(self, targetname, entity_index):
        self.calls.append(("get_center", targetname, entity_index))
        return self.center

    def move_to(self, point, *, terminal_condition, config=None, stop_on_arrival=False):
        self.calls.append(("move_to", tuple(point), terminal_condition))
        return ControlResult(
            self.move_ok,
            "reached" if self.move_ok
            else "move_to timed out before entering tolerance",
            self.move_distance,
        )


def test_step_on_faith_plate_walks_region_face_holds_in_order():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.interaction import step_on_faith_plate

    controller = FaithPlateController(center=(500.0, 500.0, 32.0))
    result = step_on_faith_plate(controller, bbox_label=2)

    assert result.ok
    assert [call[0] for call in controller.calls] == [
        "get_center", "move_to", "face_point", "move_for_duration",
    ]
    assert controller.calls[1][1] == (500.0, 500.0, 32.0)
    # The approach completes inside the region around the plate center.
    assert controller.calls[1][2].tolerance == 196.0
    assert controller.calls[2][1] == (500.0, 500.0, 32.0)
    # The entry hold is timed from the live pose (100 units out here);
    # the plate's constant is zero, so the hold is distance/speed.
    assert controller.calls[3][1:] == (
        "w",
        estimated_enter_hold_seconds(
            100.0, ControlConfig().faith_plate_enter_hold_constant_s,
            ControlConfig()),
    )


def test_step_on_faith_plate_reports_the_attempt_even_when_the_walk_times_out():
    from pbench.control.grounded_control.interaction import step_on_faith_plate

    # The launch carries the player off the target, so a walk timeout is as
    # consistent with a successful launch as with a blocked path; the
    # composite reports the attempt either way.
    controller = FaithPlateController(move_ok=False, move_distance=210.0)
    result = step_on_faith_plate(controller, bbox_label=2)

    assert result.ok
    assert result.final_distance == 210.0
    # A timed-out approach never reaches the face-and-hold entry.
    assert [call[0] for call in controller.calls] == [
        "get_center", "move_to"]


def test_step_on_faith_plate_rejects_entities_that_are_not_catapults():
    from pbench.control.grounded_control.interaction import step_on_faith_plate

    wrong_class = FaithPlateController(classname="prop_floor_button")
    assert not step_on_faith_plate(wrong_class, bbox_label=3).ok
    no_center = FaithPlateController(center=None)
    assert not step_on_faith_plate(no_center, bbox_label=3).ok


def test_step_on_faith_plate_dispatches_the_frozen_label_entity():
    from pbench.control.grounded_control import dispatch_grounded

    action = Action("step_on_faith_plate", {"obj_frame_id": 4})

    frozen = FaithPlateController()
    seen = {}
    frozen.step_on_faith_plate = lambda **kwargs: (
        seen.update(kwargs) or ControlResult(True, "stepped"))
    result = dispatch_grounded(
        action, frozen,
        resolved=ResolvedAction(
            action=action,
            entity=EntityRef(targetname="faith_plate_1", entity_index=9),
        ),
    )
    assert result.ok
    assert seen == {"plate_info": EntityRef(
        targetname="faith_plate_1", entity_index=9)}

    by_label = FaithPlateController()
    by_label.resolve_frame_id = lambda pid: EntityRef(targetname="faith_plate_1", entity_index=9)
    seen.clear()
    by_label.step_on_faith_plate = lambda **kwargs: (
        seen.update(kwargs) or ControlResult(True, "stepped"))
    assert dispatch_grounded(action, by_label).ok
    assert seen == {"plate_info": EntityRef(targetname="faith_plate_1", entity_index=9)}


class BeamController:
    """The controller surface enter_funnel relies on."""

    def __init__(self, corners, *, classname="trigger_tractorbeam",
                 player=(0.0, 0.0, 0.0), eye=None, pose_queue=None):
        self.config = ControlConfig()
        self.corners = corners
        self.classname = classname
        self.player = tuple(player)
        self.eye = tuple(eye) if eye is not None else tuple(player)
        self.pose_queue = list(pose_queue) if pose_queue else None
        self.calls = []
        self.draws = []
        self.console = SimpleNamespace(
            command=lambda command, timeout=None: self.draws.append(command))

    def _debug(self, message):
        pass

    def _resolve_entity_argument(self, entity_info, bbox_label, *,
                                 parameter_name, expected_prop_classes):
        assert expected_prop_classes == ("trigger_tractorbeam",)
        return EntityRef(targetname="beam_1", entity_index=8)

    def get_entity_classname(self, beam):
        return self.classname

    def get_world_bbox_corners(self, beam):
        self.calls.append(("get_world_bbox_corners",))
        return self.corners

    def read_pose(self):
        if self.pose_queue:
            origin = tuple(self.pose_queue.pop(0))
            return SimpleNamespace(origin=origin, eye_position=origin)
        return SimpleNamespace(
            origin=self.player, eye_position=self.eye)

    def move_to(self, point, *, terminal_condition, config=None, stop_on_arrival=False):
        self.calls.append(("move_to", tuple(point), terminal_condition))
        return ControlResult(True, "reached", 2.0)

    def face_point(self, point, *, config=None):
        self.calls.append(("face_point", tuple(point)))
        return ControlResult(True, "faced")

    def _hold_movement_key(self, key, duration_s):
        self.calls.append(("move_for_duration", key, duration_s))


def _beam_corners(center, u, v, w, half):
    from itertools import product

    return [
        tuple(
            center[i] + sx * half[0] * u[i] + sy * half[1] * v[i]
            + sz * half[2] * w[i]
            for i in range(3)
        )
        for sx, sy, sz in product((-1, 1), (-1, 1), (-1, 1))
    ]


def test_enter_funnel_walks_standoff_face_hold_in_order():
    from itertools import product

    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    # An identity-angles beam volume: long axis world +X spanning [0, 600],
    # cross sections y in [-40, 40] and z in [64, 128].
    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    controller = BeamController(corners, player=(200.0, -300.0, 96.0))
    result = enter_funnel(controller, bbox_label=2, debug=True)

    assert result.ok
    assert [call[0] for call in controller.calls] == [
        "get_world_bbox_corners", "move_to", "face_point", "move_for_duration",
    ]
    # The anchor is the axis point nearest the eye; the stand-off sits one
    # standoff constant from the axis along the anchor-to-eye ray.
    assert controller.calls[1][1] == (200.0, -_BEAM_ENTRY_STANDOFF_UNITS, 96.0)
    assert callable(controller.calls[1][2])
    assert controller.calls[2][1] == (200.0, 0.0, 96.0)
    # The hold is timed from the live axis distance (300 units here).
    beam_cfg = ControlConfig()
    assert controller.calls[3][1:] == (
        "w",
        estimated_enter_hold_seconds(
            300.0, beam_cfg.beam_enter_hold_constant_s, beam_cfg))
    # With debug on, one box marks the stand-off the walk heads for; the
    # default path draws nothing.
    assert len(controller.draws) == 1
    assert "DebugDrawBox" in controller.draws[0]

    quiet = BeamController(corners, player=(200.0, -300.0, 96.0))
    assert enter_funnel(quiet, bbox_label=2).ok
    assert quiet.draws == []


def test_enter_funnel_recovers_the_long_axis_from_rotated_obb():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    center = (100.0, 200.0, 96.0)
    corners = _beam_corners(
        center, (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
        (300.0, 40.0, 32.0))
    controller = BeamController(corners, player=(300.0, 200.0, 96.0))
    result = enter_funnel(controller, bbox_label=1)

    assert result.ok
    # The long axis points along world +Y; the player is due +X of the
    # center, so the anchor is the center and the stand-off is +X past the
    # cross-section face.
    assert controller.calls[1][1] == (
        100.0 + _BEAM_ENTRY_STANDOFF_UNITS, 200.0, 96.0)
    assert controller.calls[2][1] == center


def test_enter_funnel_rejects_entities_that_are_not_beams():
    from itertools import product

    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    wrong_class = BeamController(corners, classname="trigger_hurt")
    assert not enter_funnel(wrong_class, bbox_label=3).ok
    unavailable = BeamController(None)
    assert not enter_funnel(unavailable, bbox_label=3).ok


def test_enter_funnel_anchors_at_eye_height_on_a_vertical_beam():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    # A vertical beam authored with its transport axis on local +X pointing
    # up: the axis spans z in [0, 500] with a 40-unit square cross section.
    # The anchor is the axis point nearest the eye, so it sits at eye
    # height beside the player -- not on the ground at the beam's foot.
    corners = _beam_corners(
        (0.0, 0.0, 250.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (250.0, 40.0, 40.0))
    controller = BeamController(corners, player=(200.0, 0.0, 64.0))
    result = enter_funnel(controller, bbox_label=2)

    assert result.ok
    assert controller.calls[2][1] == (0.0, 0.0, 64.0)
    assert controller.calls[1][1] == (_BEAM_ENTRY_STANDOFF_UNITS, 0.0, 64.0)
    # The hold is timed from the live axis distance (200 units here).
    beam_cfg = ControlConfig()
    assert controller.calls[3][1:] == (
        "w",
        estimated_enter_hold_seconds(
            200.0, beam_cfg.beam_enter_hold_constant_s, beam_cfg))


def test_enter_funnel_refuses_a_beam_above_walking_reach():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    # The same vertical beam lifted off the floor: its lowest point at
    # z=100 clears the 72-unit standing hull, so walking cannot enter it.
    corners = _beam_corners(
        (0.0, 0.0, 350.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
        (250.0, 40.0, 40.0))
    controller = BeamController(corners, player=(200.0, 0.0, 0.0))
    result = enter_funnel(controller, bbox_label=2)

    assert not result.ok
    assert result.reason == "beam volume is above walking reach"


def test_enter_funnel_keys_the_axis_off_local_x_not_edge_length():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    # Local X spans [0, 200] while local Y spans [-300, 300]: the transport
    # axis is still the authored local +X, so the anchor clamps onto the +X
    # end of the beam instead of the longer side's center.
    corners = _beam_corners(
        (100.0, 0.0, 96.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        (100.0, 300.0, 32.0))
    controller = BeamController(corners, player=(500.0, 0.0, 96.0))
    result = enter_funnel(controller, bbox_label=1)

    assert result.ok
    # The projection clamps to the +X half extent, so the anchor sits on
    # the +X face and the stand-off is one 80-unit constant past it.
    assert controller.calls[2][1] == (200.0, 0.0, 96.0)
    assert controller.calls[1][1] == (
        200.0 + _BEAM_ENTRY_STANDOFF_UNITS, 0.0, 96.0)


def test_enter_funnel_anchors_off_the_eye_position():
    from itertools import product

    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    # The origin sits at x=200 but the eye at x=500: the anchor is the axis
    # point nearest the EYE, so the projection runs out to x=500.
    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    controller = BeamController(
        corners, player=(200.0, -300.0, 96.0), eye=(500.0, -300.0, 96.0))
    result = enter_funnel(controller, bbox_label=2)

    assert result.ok
    assert controller.calls[2][1] == (500.0, 0.0, 96.0)
    assert controller.calls[1][1] == (
        500.0, -_BEAM_ENTRY_STANDOFF_UNITS, 96.0)


def test_enter_funnel_anchors_off_the_eye_on_a_tilted_beam():
    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    sqrt_half = 0.5 ** 0.5
    center = (0.0, 0.0, 200.0)
    corners = _beam_corners(
        center, (sqrt_half, 0.0, sqrt_half), (0.0, 1.0, 0.0),
        (-sqrt_half, 0.0, sqrt_half), (300.0, 40.0, 32.0))
    controller = BeamController(corners, player=(200.0, 0.0, 0.0))
    result = enter_funnel(controller, bbox_label=2)

    assert result.ok
    # The eye projects onto the tilted axis at the center; the stand-off
    # runs out along the anchor-to-eye ray at that same height.
    anchor = center
    unit_out = (sqrt_half, 0.0, -sqrt_half)
    entry = tuple(
        anchor[i] + unit_out[i] * _BEAM_ENTRY_STANDOFF_UNITS
        for i in range(3))
    assert controller.calls[1][1] == pytest.approx(entry, abs=1e-6)
    assert controller.calls[2][1] == pytest.approx(anchor, abs=1e-6)


def test_enter_funnel_skips_the_hold_when_caught_during_the_approach():
    from itertools import product

    from pbench.control.controller.movement import (
        estimated_enter_hold_seconds,
    )
    from pbench.control.grounded_control.movement import (
        _BEAM_ENTRY_STANDOFF_UNITS, enter_funnel,
    )

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    # The first pose plans the stand-off; the second, read after the walk,
    # lands inside the volume -- the beam caught the player mid-approach.
    controller = BeamController(
        corners,
        pose_queue=[(200.0, -300.0, 96.0), (300.0, 0.0, 96.0)])
    result = enter_funnel(controller, bbox_label=2)

    assert result.ok
    assert [call[0] for call in controller.calls] == [
        "get_world_bbox_corners", "move_to",
    ]


def test_enter_funnel_skips_everything_when_already_inside():
    from itertools import product

    from pbench.control.grounded_control.movement import enter_funnel

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    # The starting pose is already inside the volume, so containment fires
    # before the approach: no walk, no face, no hold.
    controller = BeamController(corners, player=(300.0, 0.0, 96.0))
    result = enter_funnel(controller, bbox_label=2)

    assert result.ok
    assert [call[0] for call in controller.calls] == [
        "get_world_bbox_corners",
    ]


def test_drop_turret_from_height_dispatches_without_arguments():
    from pbench.control.grounded_control import dispatch_grounded

    action = Action("drop_turret_from_height", {})
    controller = ResolverController()
    seen = {}
    controller.drop_turret_from_height = (
        lambda **kwargs: seen.update(kwargs)
        or ControlResult(True, "attempted to drop picked turret from height")
    )

    result = dispatch_grounded(action, controller)

    assert result.ok
    assert seen == {}


def test_enter_funnel_dispatches_the_frozen_label_entity():
    from itertools import product

    from pbench.control.grounded_control import dispatch_grounded

    corners = [
        (x, y, z)
        for x, y, z in product((0.0, 600.0), (-40.0, 40.0), (64.0, 128.0))
    ]
    enter_action = Action("enter_funnel", {"obj_frame_id": 6})

    frozen = BeamController(corners)
    seen = {}
    frozen.enter_funnel = lambda **kwargs: (seen.update(kwargs)
                                          or ControlResult(True, "entered"))
    result = dispatch_grounded(
        enter_action, frozen,
        resolved=ResolvedAction(
            action=enter_action,
            entity=EntityRef(targetname="beam_1", entity_index=3),
        ),
    )
    assert result.ok
    assert seen == {"beam_info": EntityRef(
        targetname="beam_1", entity_index=3)}

    by_label = BeamController(corners)
    by_label.resolve_frame_id = lambda pid: EntityRef(targetname="beam_1", entity_index=3)
    seen.clear()
    by_label.enter_funnel = lambda **kwargs: (seen.update(kwargs)
                                            or ControlResult(True, "entered"))
    assert dispatch_grounded(enter_action, by_label).ok
    assert seen == {"beam_info": EntityRef(targetname="beam_1", entity_index=3)}

