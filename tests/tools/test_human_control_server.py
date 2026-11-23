from pathlib import Path
import sys
import types

import pytest

from pbench.control import EGOCENTRIC_ACTION_SPECS
from pbench.control.grounded_control import GROUNDED_ACTION_SPECS
from pbench.tools.human_control.server import (
    HumanControlState,
    _action_catalog,
    _map_info,
    build_parser,
)


def make_state(tmp_path: Path, *, control: str, benchmark: bool) -> HumanControlState:
    return HumanControlState(
        control=control,
        map_yaml=tmp_path / "map.yaml" if benchmark else None,
        host="127.0.0.1",
        netconport=2000,
        window_title="Portal",
        output_dir=tmp_path,
    )


@pytest.mark.parametrize(
    ("control", "benchmark", "mode"),
    [
        ("api", False, "free"),
        ("native", False, "free"),
        ("api", True, "benchmark"),
        ("native", True, "benchmark"),
    ],
)
def test_four_mode_matrix(tmp_path, control, benchmark, mode):
    state = make_state(tmp_path, control=control, benchmark=benchmark)
    assert state.mode == mode
    assert state.benchmark is benchmark


def test_action_catalog_is_exactly_agent_exposed_registry():
    catalog = _action_catalog()
    assert [item["name"] for item in catalog] == [
        spec.name for spec in (*EGOCENTRIC_ACTION_SPECS, *GROUNDED_ACTION_SPECS)
    ]
    assert all(
        set(argument) == {"name", "description", "required"}
        for action in catalog
        for argument in action["arguments"]
    )
    pickup = next(item for item in catalog if item["name"] == "approach_and_pick_up")
    assert pickup["arguments"] == [
        {
            "name": "obj_frame_id",
            "description": "positive integer object label in the current decision frame",
            "required": False,
        },
        {
            "name": "entity_info",
            "description": (
                "optional identity entered through separate targetname and "
                "entity_index fields; use exactly one of entity_info or "
                "obj_frame_id"
            ),
            "required": False,
        },
    ]


def test_entity_info_web_form_uses_separate_identity_fields():
    app_js = (
        Path(__file__).parents[2] / "pbench" / "tools" / "human_control" / "static" / "app.js"
    ).read_text(encoding="utf-8")

    assert 'data-entity-info-field="targetname"' in app_js
    assert 'data-entity-info-field="entity_index"' in app_js
    assert "args.entity_info = entityInfo" in app_js
    assert '{"targetname":"cube-1","entity_index":38}' not in app_js


def test_map_info_uses_source_override_or_default(tmp_path):
    explicit = tmp_path / "explicit.yaml"
    explicit.write_text(
        "map_id: chamber/one\nsource_map_id: workshop/custom\n",
        encoding="utf-8",
    )
    default = tmp_path / "default.yaml"
    default.write_text("map_id: chamber/two\n", encoding="utf-8")
    assert _map_info(explicit) == ("chamber/one", "workshop/custom")
    assert _map_info(default) == ("chamber/two", "pbench/chamber/two")


def test_free_mode_manual_finish(tmp_path):
    state = make_state(tmp_path, control="api", benchmark=False)
    state.finish_manual("success")
    assert state.completed is True
    assert state.stopped is True
    assert state.completion_source == "human_manual_success"


def test_benchmark_rejects_manual_finish(tmp_path):
    state = make_state(tmp_path, control="api", benchmark=True)
    with pytest.raises(ValueError, match="progress events"):
        state.finish_manual("success")


def test_snapshot_does_not_expose_benchmark_event_details(tmp_path):
    state = make_state(tmp_path, control="api", benchmark=True)
    state.history = [
        {"type": "benchmark_event", "event": {"progress_id": "oracle"}},
        {"type": "human_action", "action": {"name": "level_view"}},
    ]
    assert state.snapshot()["history"] == [state.history[1]]


def test_segmentation_display_omits_segments_without_mutating_result():
    segmentation = {
        "snapshot_id": "obs-1",
        "image_size": [960, 540],
        "objects": [{
            "bbox_label": 1,
            "entity_info": {
                "targetname": "cube-1",
                "entity_index": 42,
                "prop_class": "prop_weighted_cube",
                "semantic_class": "weighted_cube",
            },
            "segments": [[[0.1, 0.2], [0.3, 0.4]]],
        }],
    }

    displayed = HumanControlState._segmentation_for_display(segmentation)

    assert "segments" not in displayed["objects"][0]
    assert "segments" in segmentation["objects"][0]
    assert displayed["objects"][0]["entity_info"]["entity_index"] == 42


def test_native_mode_rejects_high_level_action(tmp_path):
    state = make_state(tmp_path, control="native", benchmark=False)
    with pytest.raises(ValueError, match="native mode"):
        state.execute_action({"name": "level_view", "arguments": {}})


def test_api_action_refocuses_portal_before_input(tmp_path):
    events = []

    class FakeConsole:
        def send(self, command):
            events.append(("console", command))

        def poll_raw_text(self):
            return "vscript raw output"

    class FakeControl:
        def activate_window(self):
            events.append(("window", "activate"))

        def release_all(self):
            events.append(("input", "release_all"))

    class FakeExecutor:
        def execute(self, payload):
            events.append(("executor", payload["name"]))
            return {"ok": True}

    state = make_state(tmp_path, control="api", benchmark=False)
    state.focus_wait_s = 0
    state.pause_settle_wait_s = 0
    state.console = FakeConsole()
    state.pcontrol = FakeControl()
    state.executor = FakeExecutor()
    state._foreground_window = lambda: 123
    state._restore_foreground_window = lambda handle: events.append(
        ("window", "restore", handle)
    )
    state.vscript_output = ["stale vscript output"]
    state.python_output = ["stale python output"]
    state.execute_action({"name": "level_view", "arguments": {}})

    assert events == [
        ("console", "gameui_hide"),
        ("window", "activate"),
        ("console", "unpause"),
        ("executor", "level_view"),
        ("console", "setpause"),
        ("input", "release_all"),
        ("window", "restore", 123),
    ]
    assert state.vscript_output == ["vscript raw output"]
    assert len(state.python_output) == 1
    assert "stale python output" not in state.python_output[0]
    assert '"call": "level_view"' in state.python_output[0]


def test_api_action_returns_control_even_when_executor_fails(tmp_path):
    events = []

    class FakeConsole:
        def send(self, command):
            events.append(("console", command))

    class FakeControl:
        def activate_window(self):
            events.append(("window", "activate"))

        def release_all(self):
            events.append(("input", "release_all"))

    class FailingExecutor:
        def execute(self, payload):
            raise RuntimeError("action failed")

    state = make_state(tmp_path, control="api", benchmark=False)
    state.focus_wait_s = 0
    state.pause_settle_wait_s = 0
    state.console = FakeConsole()
    state.pcontrol = FakeControl()
    state.executor = FailingExecutor()
    state._foreground_window = lambda: 456
    state._restore_foreground_window = lambda handle: events.append(
        ("window", "restore", handle)
    )

    with pytest.raises(RuntimeError, match="action failed"):
        state.execute_action({"name": "level_view", "arguments": {}})

    assert events[-3:] == [
        ("console", "setpause"),
        ("input", "release_all"),
        ("window", "restore", 456),
    ]


def test_human_api_dispatches_entity_info_without_exposing_it_to_vlm(tmp_path):
    events = []

    class FakeConsole:
        def send(self, command):
            events.append(("console", command))

    class FakeControl:
        def activate_window(self):
            events.append(("window", "activate"))

        def release_all(self):
            events.append(("input", "release_all"))

    class FakeController:
        def approach_and_pick_up(self, entity_info):
            events.append(("approach_and_pick_up", entity_info))
            return {"ok": True}

    class FailingExecutor:
        def execute(self, payload):
            pytest.fail(f"entity_info must bypass VLM executor: {payload!r}")

    state = make_state(tmp_path, control="api", benchmark=False)
    state.focus_wait_s = 0
    state.pause_settle_wait_s = 0
    state.console = FakeConsole()
    state.pcontrol = FakeControl()
    state.controller = FakeController()
    state.executor = FailingExecutor()
    state._foreground_window = lambda: None

    entity_info = {"targetname": "cube-1", "entity_index": 38}
    result = state.execute_action({
        "name": "approach_and_pick_up",
        "arguments": {"entity_info": entity_info},
    })

    assert result["result"] == {"ok": True}
    assert ("approach_and_pick_up", entity_info) in events


def test_human_api_rejects_both_entity_selection_modes(tmp_path):
    state = make_state(tmp_path, control="api", benchmark=False)
    state.console = object()
    state.executor = object()

    with pytest.raises(ValueError, match="exactly one"):
        state.execute_action({
            "name": "approach_and_pick_up",
            "arguments": {
                "obj_frame_id": 1,
                "entity_info": {"entity_index": 38},
            },
        })


def test_game_window_readiness_is_checked_after_focus_setup(tmp_path):
    events = []

    class FakeConsole:
        def send(self, command):
            events.append(("console", command))

        def command(self, command, timeout):
            events.append(("command", command, timeout))
            return "PBENCH_HUMAN_CONTROL_READY"

    class FakeControl:
        def activate_window(self):
            events.append(("window", "activate"))

    state = make_state(tmp_path, control="api", benchmark=False)
    state.focus_wait_s = 0
    state.console = FakeConsole()
    state.pcontrol = FakeControl()
    state._prepare_game_window(check_console=True)
    assert events == [
        ("console", "gameui_hide"),
        ("command", "echo PBENCH_HUMAN_CONTROL_READY", 3.0),
        ("window", "activate"),
    ]


@pytest.mark.parametrize("source", ["generic", "scene"])
def test_instance_perception_uses_selected_pipeline_and_returns_focus(
    tmp_path, monkeypatch, source
):
    events = []

    class FakeConsole:
        def send(self, command):
            events.append(("console", command))

        def poll_raw_text(self):
            return "vscript raw output"

    class FakeControl:
        def activate_window(self):
            events.append(("window", "activate"))

        def capture_window_bgr(self, image_size):
            events.append(("capture", image_size))
            return "background"

        def release_all(self):
            events.append(("input", "release_all"))

    class FakeController:
        def get_perception(self, image_size, **kwargs):
            assert source == "generic"
            return self._segment(image_size, **kwargs)

        def get_scene_perception(self, image_size, **kwargs):
            assert source == "scene"
            return self._segment(image_size, **kwargs)

        def _segment(self, image_size, **kwargs):
            events.append(("segmentation", image_size, kwargs))
            return {
                "snapshot_id": "obs-1",
                "image_size": list(image_size),
                "objects": [],
            }

        def draw_instance_bboxes(self, result, image_size, **kwargs):
            events.append((
                "draw",
                image_size,
                kwargs["background_bgr"],
                kwargs["draw_bbox_type"],
            ))
            return "overlay"

    class Encoded:
        def tobytes(self):
            return b"png"

    fake_cv2 = types.ModuleType("cv2")
    fake_cv2.imencode = lambda extension, image: (True, Encoded())
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)

    state = make_state(tmp_path, control="api", benchmark=False)
    state.focus_wait_s = 0
    state.pause_settle_wait_s = 0
    state.console = FakeConsole()
    state.pcontrol = FakeControl()
    state.controller = FakeController()
    state._foreground_window = lambda: 789
    state._restore_foreground_window = lambda handle: events.append(
        ("window", "restore", handle)
    )
    state.vscript_output = ["stale vscript output"]
    state.python_output = ["stale python output"]

    result = state.inspect_visible_instances(
        {
            "visibility_mode": "nearest_corner",
            "max_distance": 1024,
            "classnames": ["prop_portal"],
            "source": source,
        }
    )

    assert result["instance_count"] == 0
    assert state.instance_overlay_png == b"png"
    assert (
        "segmentation",
        (960, 540),
        {
            "max_distance": 1024.0,
            "classnames": ("prop_portal",),
            "visibility_mode": "nearest_corner",
            "batch_size": 2,
        },
    ) in events
    draw_event = next(event for event in events if event[0] == "draw")
    assert draw_event == ("draw", (960, 540), "background", "3d")
    assert "obs-1" in state.python_output[0]
    assert '"objects": []' in state.python_output[0]
    assert "stale python output" not in state.python_output[0]
    assert "vscript raw output" in state.vscript_output[0]
    assert "stale vscript output" not in state.vscript_output[0]
    assert events[-3:] == [
        ("console", "setpause"),
        ("input", "release_all"),
        ("window", "restore", 789),
    ]


def test_control_is_required_and_restricted():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])
    assert parser.parse_args(["--control", "api"]).control == "api"
    assert parser.parse_args(["--control", "native"]).control == "native"
