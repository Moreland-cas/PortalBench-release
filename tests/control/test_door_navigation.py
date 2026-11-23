"""Ordinary doors use exit targets; pre-entrance doors ignore old-space targets."""

from itertools import product
from types import SimpleNamespace
import json

import pytest

from pbench.control import Action, ControlConfig, ControlResult, EntityRef, GameController
from pbench.control.actions.resolution import ResolvedAction, resolve_round
from pbench.control.common.types import MovementTarget
from pbench.control.controller import door as door_movement
from pbench.control.grounded_control import dispatch_grounded
from pbench.control.grounded_control.movement import traverse_door


class DoorController:
    traverse_door_target = GameController.traverse_door_target

    def __init__(self, *, state=True, after_state=True, player=(250, 0, 0),
                 passed=False, rotation=0, category="entrance_door"):
        import math
        self.category = category
        self.config = ControlConfig()
        self.player = player
        self.calls = []
        self.states = iter((state, after_state))
        self.passed = passed
        self.rotation = rotation
        c, s = math.cos(rotation), math.sin(rotation)
        self.corners = [
            (116 + x * c - y * s, x * s + y * c, z)
            for x, y, z in product((-16, 16), (-48, 48), (0, 96))
        ]
        self.input_controller = SimpleNamespace(
            start_moving_w=lambda: self.calls.append(("start_w",)),
            end_moving_w=lambda: self.calls.append(("end_w",)))

    def _resolve_entity_argument(self, *args, **kwargs):
        return EntityRef("door", 42)

    def get_door_navigation(self, door):
        return dict(corners=self.corners, fully_open=next(self.states),
                    player_passed=self.passed, category=self.category)

    def read_pose(self):
        self.calls.append(("pose", self.player))
        return SimpleNamespace(origin=self.player, eye_position=self.player)

    def move_to(self, point, *, terminal_condition, **kwargs):
        assert terminal_condition.tolerance == 48
        self.calls.append(("move", point, kwargs))
        self.player = (point[0], point[1], 0)
        assert terminal_condition(SimpleNamespace(origin=self.player))
        return ControlResult(True)

    def aim_at(self, point, **kwargs):
        self.calls.append(("aim", point, kwargs))
        return ControlResult(True)

    def align_pose(self, point, *, terminal_condition, pose_guard, **kwargs):
        self.calls.append(("align", point, kwargs))
        pose = SimpleNamespace(origin=self.player)
        if not terminal_condition(pose):
            self.player = (point[0], point[1], self.player[2])
        assert pose_guard(SimpleNamespace(origin=self.player)) is None
        assert terminal_condition(SimpleNamespace(origin=self.player))
        return ControlResult(True)

    def _debug(self, message):
        pass


@pytest.fixture
def instant_time(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(door_movement.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(door_movement.time, "sleep",
                        lambda seconds: setattr(clock, "now", clock.now + seconds))
    return clock



@pytest.mark.parametrize("state", [False, True, None])
def test_ordinary_door_uses_entry_then_exit_targets(state, instant_time):
    controller = DoorController(state=state)
    result = traverse_door(controller, bbox_label=1)
    assert result.ok and result.requires_observation
    moves = [c for c in controller.calls if c[0] == "move"]
    assert [c[1] for c in moves] == [(196, 0, 0), (36, 0, 0)]
    assert all(c[2]["stop_on_arrival"] is False for c in moves)
    assert all(c[0] not in {"align", "start_w"} for c in controller.calls)


@pytest.mark.parametrize("x", [180, 116, 106])
def test_door_always_uses_the_same_two_waypoints(x, instant_time):
    controller = DoorController(player=(x, 0, 0))
    assert traverse_door(controller, bbox_label=1).ok
    assert [c[1] for c in controller.calls if c[0] == "move"] == [(196, 0, 0), (36, 0, 0)]


@pytest.mark.parametrize("angle", [0, 0.7, 1.5707963267948966, 3.141592653589793])
def test_door_targets_follow_authored_rotation(angle, instant_time):
    import math
    c, s = math.cos(angle), math.sin(angle)
    controller = DoorController(player=(116 + 250*c, 250*s, 0), rotation=angle)
    assert traverse_door(controller, bbox_label=1).ok
    moves = [call[1] for call in controller.calls if call[0] == "move"]
    assert moves[0] == pytest.approx((116 + 80*c, 80*s, 0))
    assert moves[1] == pytest.approx((116 - 80*c, -80*s, 0))


def test_pre_entrance_never_steers_after_coordinate_jump(instant_time):
    controller = DoorController(category="pre_entrance_door")
    def start():
        controller.calls.append(("start_w",))
        controller.player = (20000, -15000, 8000)
        controller.read_pose = lambda: pytest.fail("read old-space pose during crossing")
        controller.move_to = lambda *a, **k: pytest.fail("steered after transition")
    controller.input_controller.start_moving_w = start
    result = traverse_door(controller, bbox_label=1)
    assert result.ok and result.requires_observation
    assert [c[0] for c in controller.calls] == ["pose", "move", "aim", "start_w", "end_w"]
    assert next(c for c in controller.calls if c[0] == "aim")[1] == (116, 0, 48)
    assert instant_time.now == pytest.approx(1.25)


@pytest.mark.parametrize("entity_index,shift", [(42, (0, 0, 0)), (99, (20000, -15000, 300))])
def test_same_name_pre_entrance_uses_selected_instance_geometry(entity_index, shift, instant_time):
    controller = DoorController(category="pre_entrance_door")
    base_corners = controller.corners
    controller.player = tuple((250, 0, 0)[i] + shift[i] for i in range(3))
    controller._resolve_entity_argument = lambda *a, **kw: EntityRef("same_door", entity_index)

    def navigation(door):
        assert door == EntityRef("same_door", entity_index)
        return dict(category="pre_entrance_door", player_passed=False,
                    corners=[tuple(p[i] + shift[i] for i in range(3)) for p in base_corners])

    controller.get_door_navigation = navigation
    assert traverse_door(controller, bbox_label=1).ok
    move = next(c for c in controller.calls if c[0] == "move")
    aim = next(c for c in controller.calls if c[0] == "aim")
    assert move[1] == tuple((196, 0, 0)[i] + shift[i] for i in range(3))
    assert aim[1] == tuple((116, 0, 48)[i] + shift[i] for i in range(3))
    assert instant_time.now == pytest.approx(1.25)


def test_passed_door_rejected_before_input(instant_time):
    controller = DoorController(passed=True)
    result = traverse_door(controller, bbox_label=1)
    assert not result.ok and result.rejected and not controller.calls



def test_approach_failure_skips_crossing(instant_time):
    controller = DoorController()
    controller.move_to = lambda *a, **kw: ControlResult(False, "blocked")
    result = traverse_door(controller, bbox_label=1)
    assert not result.ok and result.reason == "blocked"
    assert all(c[0] == "pose" for c in controller.calls)


def test_ordinary_crossing_failure_requires_observation(instant_time):
    controller = DoorController(player=(180, 0, 0))
    calls = []
    def move(*args, **kwargs):
        calls.append(args)
        return ControlResult(len(calls) == 1, "blocked")
    controller.move_to = move
    result = traverse_door(controller, bbox_label=1)
    assert not result.ok and result.requires_observation


def test_pre_entrance_abort_releases_forward(instant_time):
    controller = DoorController(category="pre_entrance_door")
    result = traverse_door(controller, bbox_label=1,
        should_abort=lambda: "player died" if ("start_w",) in controller.calls else None)
    assert not result.ok and result.requires_observation
    assert controller.calls[-1] == ("end_w",)


def test_pre_entrance_hold_respects_budget(instant_time):
    controller = DoorController(category="pre_entrance_door")
    result = traverse_door(controller, bbox_label=1, timeout_s=0.1)
    assert not result.ok and result.requires_observation
    assert instant_time.now == pytest.approx(0.1)
    assert controller.calls[-1] == ("end_w",)


def test_move_to_door_uses_exact_same_traversal_path():
    entity = EntityRef("airlock", 12)
    calls = []
    controller = SimpleNamespace(
        config=ControlConfig(),
        traverse_door_target=lambda door, **kwargs: calls.append((door, kwargs)) or ControlResult(False, "already passed", rejected=True),
        navigate_to_world_target=lambda *a, **kw: pytest.fail("door hit must use traversal"),
    )
    action = Action("move_to_image_point", {"image_xy": [0.5, 0.5]})
    resolved = ResolvedAction(action, world_target=(100, 0, 64), movement_door=entity)
    result = dispatch_grounded(action, controller, resolved=resolved)
    assert result.rejected
    assert calls[0][0] == entity and calls[0][1]["timeout_s"] == controller.config.move_approach_timeout_s


def test_image_move_preserves_door_identity_from_resolution_to_execution():
    entity = EntityRef("airlock", 12)
    controller = SimpleNamespace(
        config=ControlConfig(),
        movement_target_from_image_point=lambda xy: MovementTarget((100, 0, 64), entity),
        traverse_door_target=lambda door, **kwargs: (
            ControlResult(True, "crossed", requires_observation=True)
            if door == entity else pytest.fail("lost door identity")),
        world_point_from_image_point=lambda *a: pytest.fail("recast against a new frame"))
    action = Action("move_to_image_point", {"image_xy": [0.5, 0.5]})
    plan, = resolve_round([action], controller)
    assert plan.movement_door == entity
    assert dispatch_grounded(action, controller, resolved=plan).requires_observation


def test_trace_query_keeps_door_and_coordinate_compatibility():
    payload = dict(hit=True, hit_pos=[100, 0, 64],
                   door=dict(targetname="airlock", entity_index=12))
    core = GameController(object(), SimpleNamespace(command=lambda *a, **k: json.dumps(payload)),
                          ensure_vscript=False)
    assert core.movement_target_from_image_point([0.5, 0.5]) == MovementTarget(
        (100, 0, 64), EntityRef("airlock", 12))
    assert core.world_point_from_image_point([0.5, 0.5]) == (100, 0, 64)


@pytest.mark.parametrize("returned_index", [30, 90])
def test_door_navigation_checks_exact_index_even_when_names_match(returned_index):
    controller = DoorController()
    payload = dict(hit=True, targetname="@entrance_airlock_door",
                   entity_index=returned_index, fully_open=False,
                   player_passed=False, corners=controller.corners)
    core = GameController(object(), SimpleNamespace(command=lambda *a, **k: json.dumps(payload)),
                          ensure_vscript=False)
    door = EntityRef("@entrance_airlock_door", 90)
    if returned_index == 90:
        assert core.get_door_navigation(door)["entity_index"] == 90
    else:
        with pytest.raises(RuntimeError, match="door navigation response is incomplete"):
            core.get_door_navigation(door)


def test_unknown_door_query_preserves_event_state_without_extra_commands():
    payload = dict(hit=True, targetname="@exit_door", entity_index=336,
                   fully_open=False, state_known=False, player_passed=False,
                   corners=DoorController().corners)
    commands = []

    def command(value, **kwargs):
        commands.append(value)
        return json.dumps(payload)

    core = GameController(object(), SimpleNamespace(command=command), ensure_vscript=False)
    result = core.get_door_navigation(EntityRef("@exit_door", 336))
    assert result["state_known"] is False
    assert result["fully_open"] is False
    assert commands == ['script printl(PBench.ApiControl.DoorNavigationJson("@exit_door",336))']


@pytest.mark.parametrize("category", [None, "", "entity", "pre_entrance_door"])
@pytest.mark.parametrize("entity_index", [34, 94])
def test_airlock_query_classifies_legacy_category_without_rebinding_twin(category, entity_index):
    corners = DoorController().corners
    payload = dict(hit=True, targetname="@entrance_airlock_door",
                   entity_index=entity_index, fully_open=True,
                   player_passed=False, corners=corners)
    if category is not None:
        payload["category"] = category
    core = GameController(object(), SimpleNamespace(command=lambda *a, **kw: json.dumps(payload)),
                          ensure_vscript=False)
    result = core.get_door_navigation(EntityRef("@entrance_airlock_door", entity_index))
    assert result["category"] == "pre_entrance_door"
    assert result["entity_index"] == entity_index
    assert result["corners"] == tuple(corners)
