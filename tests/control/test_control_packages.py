"""Public imports and ownership boundaries of the control packages."""

import ast
import importlib
from pathlib import Path

import pytest


@pytest.mark.parametrize(("pkg", "mod", "names"), [
    ("controller", "controller.game", ("GameController",)),
    ("timed_input", "timed_input.executor",
     ("TimedInputExecutor", "InputSequenceResult")),
])
def test_package_reexports_resolve_to_same_objects(pkg, mod, names):
    package = importlib.import_module(f"pbench.control.{pkg}")
    canonical = importlib.import_module(f"pbench.control.{mod}")
    for name in names:
        assert getattr(package, name) is getattr(canonical, name)


def test_core_control_is_self_contained_without_grounded_control():
    """The core packages never import the optional grounded_control."""
    import pbench.control
    core = [*Path(pbench.control.__file__).parent.glob("*.py"),
            *Path(pbench.control.__file__).parent.glob("controller/*.py"),
            *Path(pbench.control.__file__).parent.glob("timed_input/*.py"),
            *Path(pbench.control.__file__).parent.glob("actions/*.py"),
            *Path(pbench.control.__file__).parent.glob("perception/*.py"),
            *Path(pbench.control.__file__).parent.glob("common/*.py")]
    for path in core:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            # Optional metadata and dispatch are loaded only on explicit use.
            if (isinstance(node, ast.ImportFrom) and node.module
                    and "grounded_control" in node.module
                    and node.col_offset == 0):
                assert False, path


def test_common_has_no_controller_or_platform_imports():
    import pbench.control.common as common
    for path in Path(common.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith((
                    "pbench.control.controller", "pbench.control.timed_input", "pbench.env",
                )), path


def test_extracted_skill_uses_controller_override_and_shared_config():
    from pbench.control import GameController, ControlConfig, ControlResult

    class Controller(GameController):
        def aim_at(self, point, **kwargs):
            self.received = (point, kwargs)
            return ControlResult(True, "override")

    controller = Controller(object(), object(), config=ControlConfig(), ensure_vscript=False)
    controller.get_center = lambda *identity: (1, 2, 3)
    result = controller.aim_at_entity({"targetname": "cube"}, config=controller.config)
    assert result.ok
    assert controller.received[0] == (1, 2, 3)
    assert controller.received[1]["config"] is controller.config


def test_core_runs_with_grounded_control_deleted():
    """Simulate deleting the grounded_control package entirely."""
    import subprocess
    import sys
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    code = """
import importlib.abc
import sys


class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("pbench.control.grounded_control"):
            raise ModuleNotFoundError("grounded_control was deleted", name=fullname)
        return None


sys.meta_path.insert(0, Blocker())

import pbench.control as control
from pbench.harnesses.pbench_baseline_harness.actions import ActionBatch
from pbench.harnesses.pbench_baseline_harness.prompts import build_agent_system_prompt

batch = ActionBatch.from_value({"actions": [
    {"name": "turn", "arguments": {"direction": "left", "degrees": 10}},
    {"name": "fire_portal", "arguments": {"portal_color": "blue"}},
]})
batch.validate()
assert "## Action catalog" in build_agent_system_prompt()

controller = control.GameController.__new__(control.GameController)
try:
    controller.pickup_cube
    raise SystemExit("extended skill resolved although the package is gone")
except AttributeError as exc:
    assert "pickup_cube" in str(exc)
print("core ok without grounded_control")
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=repo_root)
