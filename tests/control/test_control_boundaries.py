"""Behavioral boundaries of the core controller and optional composites."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbench.control import (
    Action, ActionExecutor, ControlConfig, ControlResult, EntityRef,
    GameController, TimedInputExecutor,
)
from pbench.control.actions import get_action_catalog
from pbench.control.grounded_control import GroundedController


@pytest.mark.parametrize("module", [
    "egocentric_control", "registry", "instance_protocol", "rendering",
    "common.input_sequence", "common.segmentation", "controller.instance_queries",
    "controller.high_level", "timed_input.low_level",
])
def test_removed_compatibility_modules_are_not_importable(module):
    import importlib

    name = f"pbench.control.{module}"
    with pytest.raises(ModuleNotFoundError) as error:
        importlib.import_module(name)
    assert error.value.name == name


def test_navigation_accepts_only_the_image_point():
    for extra in ("timeout", "timeout_s", "tolerance"):
        action = Action.from_value({
            "name": "move_to_image_point",
            "arguments": {"image_xy": [0.5, 0.5], extra: 1.0},
        })
        with pytest.raises(ValueError, match="unsupported arguments"):
            action.validate(allow_grounded=True)
    Action("move_to_image_point", {"image_xy": [0.5, 0.5]}).validate(allow_grounded=True)


def test_core_import_and_atomic_validation_never_load_extensions():
    code = """
import importlib.abc
import sys

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith('pbench.control.grounded_control'):
            raise AssertionError('core attempted to load extended skills')

sys.meta_path.insert(0, Blocker())
from pbench.control import GameController, Action
from pbench.harnesses.pbench_baseline_harness.actions import ActionBatch, decision_schema
controller = GameController(object(), object(), ensure_vscript=False)
assert not hasattr(controller, 'pickup_cube')
Action('press_button').validate()
ActionBatch.from_value({'actions': [{'name': 'wait', 'arguments': {'seconds': 0}}]}).validate()
decision_schema()
"""
    subprocess.run([sys.executable, "-c", code], check=True,
                   cwd=Path(__file__).resolve().parents[2])


def test_explicit_extension_uses_core_overrides_and_shared_input():
    calls = []
    inputs = SimpleNamespace(interact=lambda: calls.append("use"))
    config = ControlConfig(instant_action_post_delay_s=0)
    core = GameController(inputs, object(), config=config, ensure_vscript=False)
    core.level_view = lambda **kwargs: (
        calls.append(("level", kwargs["config"])) or ControlResult(True)
    )
    core.get_held_entity = lambda: (EntityRef("cube-1", 7),
                                    "prop_weighted_cube")
    extended = GroundedController(core)

    assert extended.tap_use(intent="drop").ok
    assert calls == ["use"]
    assert extended.input_controller is core.input_controller
    assert not hasattr(core, "drop_cube")
    calls.clear()
    assert not hasattr(extended, "drop_cube")
    # Removed manual conveniences are not submittable actions.
    result = ActionExecutor(core).execute(Action("drop_cube"))
    assert not result.ok and result.rejected


def test_extension_local_overrides_are_used_by_composites():
    calls = []
    inputs = SimpleNamespace(shoot_left=lambda: calls.append("left"))
    config = ControlConfig(instant_action_post_delay_s=0)
    core = GameController(inputs, object(), config=config, ensure_vscript=False)
    core.get_held_entity = lambda: None

    class Extended(GroundedController):
        def aim_at_image_point(self, image_xy, *, config=None):
            calls.append(("aim", tuple(image_xy)))
            return ControlResult(True, "aimed at image point")

    assert Extended(core).fire_portal_at((0.5, 0.5), "blue").ok
    assert calls == [("aim", (0.5, 0.5)), "left"]


def test_release_keeps_persistent_crouch_until_forced():
    calls = []
    inputs = SimpleNamespace(
        start_duck=lambda: calls.append("duck"),
        end_duck=lambda: calls.append("stand"),
        release_all=lambda exclude=(): calls.append(("release", tuple(sorted(exclude)))),
    )
    core = GameController(inputs, object(), ensure_vscript=False)
    extended = GroundedController(core)
    core.crouch()
    extended.release_inputs()
    core.uncrouch()
    core.crouch()
    core.release_all_inputs()
    assert calls == ["duck", ("release", ("ctrl",)), "stand", "duck",
                     ("release", ())]


def test_public_snapshot_is_detached_from_frame_resolution():
    core = GameController(object(), object(), ensure_vscript=False)
    core.perception._latest_segmentation = {"objects": [{
        "bbox_label": 1,
        "entity_info": {"targetname": "cube", "entity_index": 7,
                        "prop_class": "prop_weighted_cube"},
    }]}
    core.perception.latest_snapshot["objects"].clear()
    assert core.resolve_bbox_label(1) == EntityRef(entity_index=7)
    with pytest.raises(ValueError, match="not present"):
        core.resolve_bbox_label(2)


def test_agent_catalog_stays_atomic_when_extensions_are_installed():
    atomic = {item["name"] for item in get_action_catalog()}
    assert atomic == {
        "move_for_duration", "turn", "level_view", "look_up", "look_down",
        "press_button", "pick_up", "drop", "fire_portal",
        "jump", "wait", "crouch",
        "uncrouch",
    }
    extended = {item["name"] for item in get_action_catalog(include_grounded=True)}
    assert {"approach_and_pick_up", "move_to_image_point", "aim_at_entity"} <= extended
    assert "throw" not in extended
    with pytest.raises(ValueError, match="unsupported action"):
        Action("pickup_cube", {"obj_global_id": "object_1"}).validate()


def test_optional_catalog_does_not_hide_broken_extension_imports(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def broken_import(name, *args, **kwargs):
        if name == "pbench.control.grounded_control.specs":
            raise ModuleNotFoundError("missing nested dependency", name="broken_dependency")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", broken_import)
    with pytest.raises(ModuleNotFoundError, match="nested dependency"):
        get_action_catalog(include_grounded=True)


def test_runtime_factories_share_the_input_backend():
    from pbench.env.runtime import PortalRuntime

    runtime = PortalRuntime.__new__(PortalRuntime)
    runtime._pcontrol = SimpleNamespace(input=object())
    runtime._pconsole = object()
    assert type(runtime.create_game_controller(ensure_vscript=False)) is GameController
    executor = runtime.create_timed_input_executor()
    assert executor.input is runtime._pcontrol.input
    assert type(executor) is TimedInputExecutor
