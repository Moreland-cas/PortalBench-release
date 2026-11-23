"""Behavioral regressions for bounded progress and moving-player aiming."""

from types import SimpleNamespace

import pytest

from pbench.control import ControlConfig, ControlResult, PlayerPose
from pbench.control.common.conditions import NearPoint
from pbench.control.common.progress import ProgressWindow


@pytest.fixture
def simulated_time(monkeypatch):
    clock = SimpleNamespace(now=0.0)

    def advance(seconds):
        clock.now += seconds

    monkeypatch.setattr("time.monotonic", lambda: clock.now)
    monkeypatch.setattr("time.sleep", advance)
    return clock


def pose(x=0.0, *, yaw=0.0, pitch=0.0, z=0.0):
    return PlayerPose((x, 0, z), (pitch, yaw, 0),
                      (x, 0, z + 64), (pitch, yaw, 0), {})


@pytest.mark.parametrize("speed,expected", [(0, False), (20, False), (80, True), (175, True)])
def test_walking_progress_and_long_route(controller, fake_control, monkeypatch,
                                         simulated_time, speed, expected):
    monkeypatch.setattr(controller, "read_pose",
                        lambda **kw: pose(speed * simulated_time.now))
    result = controller.move_to((1250, 0, 0), terminal_condition=NearPoint((1250, 0, 0), 48))
    # 80 units/s is productive but cannot finish before the 10s hard cap.
    if speed == 80:
        assert not result.ok and "timed out" in result.reason
        assert simulated_time.now >= 10
    else:
        assert result.ok == expected
        if expected:
            assert 6.8 < simulated_time.now < 10
        else:
            assert "no progress" in result.reason
            assert 1 <= simulated_time.now <= 1.3
    assert fake_control.calls[-1][0] == "end_moving_w"


def test_near_movement_uses_small_threshold(controller, monkeypatch, simulated_time):
    monkeypatch.setattr(controller, "read_pose",
                        lambda **kw: pose(10 * simulated_time.now))
    result = controller.move_to((90, 0, 0), terminal_condition=NearPoint((90, 0, 0), 48))
    assert result.ok and simulated_time.now > 4


def test_arrival_wins_over_stall(controller, monkeypatch, simulated_time):
    monkeypatch.setattr(controller, "read_pose",
                        lambda **kw: pose(60 if simulated_time.now >= 1 else 0))
    result = controller.move_to((90, 0, 0), terminal_condition=NearPoint((90, 0, 0), 48))
    assert result.ok


def test_long_initial_turn_does_not_consume_walking_progress_window(
        controller, monkeypatch, simulated_time):
    def current_pose(**kw):
        return pose(max(0, simulated_time.now - 2) * 175,
                    yaw=max(0, 120 - 60 * simulated_time.now))
    monkeypatch.setattr(controller, "read_pose", current_pose)
    result = controller.move_to((500, 0, 0), terminal_condition=NearPoint((500, 0, 0), 48))
    assert result.ok and simulated_time.now > 4


def test_later_block_is_not_subsidized_by_earlier_progress(controller, monkeypatch,
                                                        simulated_time):
    monkeypatch.setattr(controller, "read_pose",
                        lambda **kw: pose(min(simulated_time.now, 3) * 175))
    result = controller.move_to((2000, 0, 0), terminal_condition=NearPoint((2000, 0, 0), 48))
    assert not result.ok and "no progress" in result.reason
    assert 4 <= simulated_time.now <= 4.6


def test_oscillation_does_not_refresh_progress():
    window = ProgressWindow(1, 4)
    for i in range(10):
        assert not window.stalled(i / 10, 100 if i % 2 else 98)
    assert window.stalled(1.01, 98)


def test_view_input_failure_exits_early(controller, monkeypatch, simulated_time):
    monkeypatch.setattr(controller, "read_pose", lambda **kw: pose(yaw=90))
    result = controller.aim_at((1000, 0, 64))
    assert not result.ok and "no progress" in result.reason
    assert 1 <= simulated_time.now < 1.2


def test_view_tolerance_returns_immediately(controller, fake_control, monkeypatch,
                                          simulated_time):
    monkeypatch.setattr(controller, "read_pose", lambda **kw: pose(yaw=1.8, pitch=-1.8))
    assert controller._aim_angles(0, 0).ok
    assert simulated_time.now == 0 and fake_control.calls == []


def test_productive_slow_view_alignment_can_exceed_old_timeout(
        controller, monkeypatch, simulated_time):
    monkeypatch.setattr(controller, "read_pose",
                        lambda **kw: pose(yaw=max(0, 75 - 10 * simulated_time.now)))
    result = controller.aim_at((1000, 0, 64))
    assert result.ok and 7 < simulated_time.now < 10


@pytest.mark.parametrize("action", ["turn", "level_view", "look_up", "look_down"])
def test_angle_targets_ignore_translation(controller, monkeypatch, simulated_time, action):
    state = {"yaw": 0.0, "pitch": 20.0}

    def mouse(du, dv):
        state["yaw"] += du * controller.config.mouse_degrees_per_unit / controller.config.yaw_mouse_sign
        state["pitch"] += dv * controller.config.mouse_degrees_per_unit / controller.config.pitch_mouse_sign

    monkeypatch.setattr(controller.input_controller, "move_mouse", mouse)
    monkeypatch.setattr(controller, "read_pose", lambda **kw: pose(
        simulated_time.now * 2000, z=simulated_time.now * 1000, **state))
    if action == "turn":
        result = controller.turn("left", 60)
        assert abs(state["yaw"] - 60) <= 2 and state["pitch"] == 20
    else:
        result = getattr(controller, action)()
        target = {"level_view": 0, "look_up": -89, "look_down": 89}[action]
        assert abs(state["pitch"] - target) <= 2 and state["yaw"] == 0
    assert result.ok and simulated_time.now < 2


@pytest.mark.parametrize("distance,velocity,expected", [
    (885, [0, 0, 0], 0.6), (1770, [0, 0, 0], 0.3000082),
    (10000, [0, 0, 0], 0.2), (50, [0, 0, 0], 2.0),
    (885, [175, 0, 0], 1.0), (885, [0, 0, -200], 1.0),
    (885, [40, 0, 0], 0.6), (885, [40.01, 0, 0], 1.0),
    (885, [30, 30, 0], 1.0),
    (885, None, 0.6),
])
def test_world_aim_tolerance_uses_distance_and_engine_velocity(
        controller, monkeypatch, simulated_time, distance, velocity, expected):
    first = PlayerPose((0, 0, 0), (0, 20, 0), (0, 0, 64), (0, 20, 0),
                       {"velocity": velocity})
    poses = iter([first, pose()])
    monkeypatch.setattr(controller, "read_pose", lambda **kw: next(poses))
    configs = []
    monkeypatch.setattr("pbench.control.controller.view.apply_view_correction",
                        lambda inputs, cfg, *args, **kw: configs.append(cfg))
    assert controller.aim_at((distance, 0, 64)).ok
    assert configs[0].yaw_tolerance_deg == pytest.approx(expected)
    assert configs[0].pitch_tolerance_deg == pytest.approx(expected)
    assert controller.config.yaw_tolerance_deg == 2


def test_world_aim_updates_tolerance_when_motion_stops(controller, monkeypatch, simulated_time):
    moving = PlayerPose((0, 0, 0), (0, 2, 0), (0, 0, 64), (0, 2, 0), {"velocity": [41, 0, 0]})
    stopped = PlayerPose((0, 0, 0), (0, 0.8, 0), (0, 0, 64), (0, 0.8, 0), {"velocity": [0, 0, 0]})
    poses = iter([moving, stopped, pose()])
    monkeypatch.setattr(controller, "read_pose", lambda **kw: next(poses))
    tolerances = []
    monkeypatch.setattr("pbench.control.controller.view.apply_view_correction",
                        lambda inputs, cfg, *args, **kw: tolerances.append(cfg.yaw_tolerance_deg))
    assert controller.aim_at((885, 0, 64)).ok
    assert tolerances == pytest.approx([1, 0.6])


def test_world_point_aim_tracks_translation(controller, monkeypatch, simulated_time):
    state = {"yaw": 0.0, "pitch": 0.0}

    def mouse(du, dv):
        state["yaw"] -= du * controller.config.mouse_degrees_per_unit
        state["pitch"] += dv * controller.config.mouse_degrees_per_unit

    monkeypatch.setattr(controller.input_controller, "move_mouse", mouse)
    monkeypatch.setattr(controller, "read_pose", lambda **kw: pose(
        simulated_time.now * 100, **state))
    assert controller.aim_at((500, 500, 64)).ok
    # Movement toward the target's X changes required yaw beyond the initial 45 degrees.
    assert state["yaw"] > 45


@pytest.mark.parametrize("direction", ["left", "right", "up", "down"])
@pytest.mark.parametrize("degrees,tolerance", [(10, 2), (90, 4.5), (180, 9)])
def test_turn_uses_fixed_proportional_tolerance_without_mutating_precise_config(
        controller, monkeypatch, direction, degrees, tolerance):
    monkeypatch.setattr(controller, "read_pose", lambda: pose())
    precise_config = controller.config
    captured = []

    def align(yaw, pitch, *, config):
        captured.append(config)
        return ControlResult(True, "view aligned")

    monkeypatch.setattr(controller, "_aim_angles", align)
    assert controller.turn(direction, degrees).ok
    assert captured[0].yaw_tolerance_deg == tolerance
    assert captured[0].pitch_tolerance_deg == tolerance
    assert captured[0].view_near_gain == 1
    assert controller.config is precise_config
    assert precise_config.yaw_tolerance_deg == 2
    assert precise_config.view_near_gain == 0.6


def test_fast_turn_returns_inside_percentage_tolerance_while_aim_still_corrects(
        controller, monkeypatch, simulated_time):
    poses = iter([pose(), pose(yaw=86)])
    monkeypatch.setattr(controller, "read_pose", lambda **kw: next(poses))
    calls = []
    monkeypatch.setattr(controller.input_controller, "move_mouse", lambda *args: calls.append(args))
    assert controller.turn("left", 90).ok
    assert calls == []
    # The same four-degree residual is outside precise aiming's two-degree band.
    poses = iter([pose(yaw=86), pose(yaw=90)])
    assert controller._aim_angles(90, None).ok
    assert calls


@pytest.mark.parametrize("yaw,pitch,expected,ticks", [
    (1.5, 5, (0, -45), 3),  # both axes must be strictly below five degrees
    (5, 1.5, (45, 0), 3),
    (1.5, 4, (0, -36), 1),
    (4, 1.5, (36, 0), 1),
    (60, -60, (909, 909), 3),
])
def test_sampled_view_dead_zones_damping_and_step_cap(
        controller, fake_control, monkeypatch, simulated_time, yaw, pitch, expected, ticks):
    poses = iter([pose(yaw=yaw, pitch=pitch), pose()])
    monkeypatch.setattr(controller, "read_pose", lambda **kw: next(poses))
    assert controller._aim_angles(0, 0).ok
    assert len(fake_control.calls) == ticks
    assert tuple(sum(call[axis] for call in fake_control.calls) for axis in (1, 2)) == expected
    assert all(call[0] == "move_mouse" and max(abs(call[1]), abs(call[2])) <= controller.config.max_mouse_units_per_tick
               for call in fake_control.calls)
    assert simulated_time.now == pytest.approx(ticks / 30)


def test_slow_view_queries_do_not_trigger_input_or_query_bursts(
        controller, monkeypatch, simulated_time):
    events = []
    state = {"yaw": 24.0}
    pending = []

    def read(**kwargs):
        events.append(("read", simulated_time.now))
        # The engine consumes the previous input before the next observation.
        state["yaw"] -= sum(pending) * controller.config.mouse_degrees_per_unit
        pending.clear()
        simulated_time.now += 0.2
        return pose(yaw=state["yaw"])

    def mouse(du, dv):
        events.append(("mouse", simulated_time.now))
        pending.append(du)

    monkeypatch.setattr(controller, "read_pose", read)
    monkeypatch.setattr(controller.input_controller, "move_mouse", mouse)
    assert controller.aim_at((1000, 0, 64)).ok
    assert len([kind for kind, _ in events if kind == "mouse"]) >= 3
    assert [kind for kind, _ in events[:5]] == ["read", "mouse", "mouse", "mouse", "read"]
    for index, (kind, when) in enumerate(events[:-1]):
        if kind == "mouse":
            assert events[index + 1][1] - when == pytest.approx(1 / 30)


def test_view_switches_sampling_from_measured_errors_and_replaces_budget(
        controller, fake_control, monkeypatch, simulated_time):
    readings = []
    poses = iter([pose(yaw=30), pose(yaw=-4), pose()])

    def read(**kwargs):
        readings.append(simulated_time.now)
        return next(poses)

    monkeypatch.setattr(controller, "read_pose", read)
    assert controller.aim_at((1000, 0, 64)).ok
    assert readings == pytest.approx([0, 0.1, 0.1 + 1 / 30])
    # Three coarse positive commands, then one fresh negative correction.
    assert [call[1] for call in fake_control.calls] == [152, 152, 151, -36]


def test_tiny_view_budget_is_not_lost_or_repeated_between_reads(
        controller, fake_control, monkeypatch, simulated_time):
    poses = iter([pose(yaw=30), pose()])
    monkeypatch.setattr(controller, "read_pose", lambda **kw: next(poses))
    cfg = ControlConfig(view_max_step_deg=0.066)
    assert controller.aim_at((1000, 0, 64), config=cfg).ok
    assert fake_control.calls == [("move_mouse", 1, 0)]
    assert simulated_time.now == pytest.approx(0.1)


def test_default_post_action_delay_is_zero(controller, simulated_time):
    controller._wait_after_instant_action(controller.config)
    assert simulated_time.now == 0


def test_aim_scene_trace_does_not_use_walk_blockers(controller, fake_console):
    fake_console.responses.append('{"hit":true,"hit_pos":[1,2,3]}')
    assert controller.world_point_from_image_point((0.5, 0.5)) == (1, 2, 3)
    assert ",false))" in fake_console.commands[-1][0]


def test_missing_scene_hit_rejects_both_aim_and_shot():
    from pbench.control import Action, resolve_round
    def no_hit(xy):
        raise RuntimeError("no surface")
    controller = SimpleNamespace(world_point_from_image_point=no_hit)
    for name, args in [("aim_at_image_point", {}), ("fire_portal_at", {"portal_color": "blue"})]:
        plans = resolve_round([Action(name, {"image_xy": [0.5, 0.5], **args})], controller)
        assert isinstance(plans[0], ControlResult) and plans[0].rejected
