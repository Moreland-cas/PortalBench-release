from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def map_spec_raw() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "map_id": "workshop/test_map",
        "tick_interval": 0.1,
        "entities": {
            "entrance_door": {
                "targetname": "entrance-door",
                "classname": "prop_testchamber_door",
            },
            "exit_door": {
                "targetname": "exit-door",
                "classname": "prop_testchamber_door",
            },
            "cube": {
                "targetname": "cube-1",
                "classname": "prop_weighted_cube",
                "entity_index": 42,
            },
            "pedestal": {
                "targetname": "pedestal-1",
                "classname": "prop_button",
            },
        },
        "seen": ["cube", "pedestal"],
        "triggers": [
            {"target": "pedestal", "output": "OnPressed"},
        ],
        "progress": [
            {
                "index": 1,
                "id": "entered",
                "predicate": "(entrance_door, HasPlayerPassed)",
                "reference_steps": [
                    {
                        "predicate": "(entrance_door, HasPlayerPassed)",
                    }
                ],
            },
            {
                "index": 2,
                "id": "solved",
                "predicate": "(exit_door, HasPlayerPassed)",
                "reference_steps": [
                    {
                        "predicate": "(cube, IsHeld)",
                    },
                    {
                        "predicate": "(pedestal, IsPressed)",
                    },
                    {
                        "predicate": "(exit_door, HasPlayerPassed)",
                    },
                ],
            },
        ],
    }


@pytest.fixture
def normalized_map_spec(map_spec_raw, tmp_path, monkeypatch):
    from pbench.maps.core.map_spec import normalize_map_spec
    from pbench.maps.core import map_spec as maps
    import yaml

    source = tmp_path / "repository-test-map.yaml"
    source.write_text(yaml.safe_dump(map_spec_raw, sort_keys=False), encoding="utf-8")
    original = maps.map_id_to_spec_path
    monkeypatch.setattr(maps, "map_id_to_spec_path", lambda map_id:
                        source if map_id == map_spec_raw["map_id"] else original(map_id))

    return normalize_map_spec(
        copy.deepcopy(map_spec_raw),
        map_id=map_spec_raw["map_id"],
    )


@pytest.fixture
def successful_session_payload() -> dict[str, Any]:
    return {
        "schema_version": 4,
        "run": {
            "run_id": "run-success",
            "map_id": "workshop/test_map",
            "created_time": "2026-08-12T00:00:00",
            "time_limit_seconds": 60.0,
        },
        "lives": [
            {
                "life_id": 1,
                "time_start": 0.0,
                "time_end": 10.0,
                "seen": ["cube-1"],
                "events": [
                    {
                        "event_type": "seen",
                        "seen_entity": "cube-1",
                        "life_time": 1.0,
                    },
                    {
                        "event_type": "progress",
                        "progress_id": "entered",
                        "life_time": 3.0,
                        "effort": {
                            "path_integral": 12.0,
                            "yaw_integral": 4.0,
                            "pitch_integral": 1.0,
                        },
                    },
                    {
                        "event_type": "event",
                        "device": "portal",
                        "trigger_function": "OnPlacedSuccessfully",
                        "life_time": 4.0,
                        "damage_taken": 2.0,
                    },
                    {
                        "event_type": "player_death",
                        "life_time": 10.0,
                        "damage_taken": 5.0,
                        "custom_field": "preserved",
                    },
                ],
            },
            {
                "life_id": 2,
                "time_start": 0.0,
                "time_end": 8.0,
                "seen": ["pedestal-1"],
                "events": [
                    # A new life replays the earlier milestone before solving;
                    # the engine's strictly ordered progress latch resets on death.
                    {
                        "event_type": "progress",
                        "progress_id": "entered",
                        "life_time": 0.5,
                    },
                    {
                        "event_type": "trigger",
                        "trigger_entity": "pedestal-1",
                        "trigger_function": "OnPressed",
                        "life_time": 1.0,
                    },
                    {
                        "event_type": "progress",
                        "progress_id": "solved",
                        "life_time": 6.0,
                        "effort": {
                            "path_integral": 30.0,
                            "yaw_integral": 8.0,
                            "pitch_integral": 2.0,
                        },
                    },
                ],
            },
        ],
    }


@pytest.fixture
def failed_session_payload() -> dict[str, Any]:
    return {
        "schema_version": 4,
        "run": {
            "run_id": "run-failed",
            "map_id": "workshop/test_map",
            "time_limit_seconds": 60.0,
        },
        "lives": [
            {
                "life_id": 1,
                "time_start": 0.0,
                "time_end": 60.0,
                "seen": [],
                "events": [
                    {"event_type": "time_is_up", "life_time": 60.0},
                ],
            }
        ],
    }


@pytest.fixture
def write_yaml(tmp_path):
    import yaml

    def _write(payload: Any, name: str = "spec.yaml") -> Path:
        path = tmp_path / name
        path.write_text(
            yaml.safe_dump(payload, sort_keys=False),
            encoding="utf-8",
        )
        return path

    return _write


class FakePortalControl:
    def __init__(self):
        self.calls: list[tuple[Any, ...]] = []

    def __getattr__(self, name):
        if name.startswith(("start_", "end_")):
            def _record(*args, **kwargs):
                self.calls.append((name, *args, kwargs))

            return _record
        raise AttributeError(name)

    def move_mouse(self, du: int, dv: int):
        self.calls.append(("move_mouse", du, dv))


class FakePortalConsole:
    def __init__(self, responses: list[str] | None = None):
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self.responses = list(responses or [])

    def command(self, command: str, **kwargs):
        self.commands.append((command, kwargs))
        return self.responses.pop(0) if self.responses else ""


@pytest.fixture
def fake_control():
    return FakePortalControl()


@pytest.fixture
def fake_console():
    return FakePortalConsole()


@pytest.fixture
def controller(fake_control, fake_console):
    from pbench.control import GameController

    return GameController(fake_control, fake_console)


@pytest.fixture
def grounded_controller(controller):
    from pbench.control.grounded_control import GroundedController

    return GroundedController(controller)
