import json

import pytest

from pbench.env.benchmark.record import BenchmarkRecord
from pbench.env.benchmark.trigger_matcher import TriggerMatcher


MAP_SPEC = {
    "triggers": [
        {"targetname": "floor-button", "output": "OnPressed"},
        {"targetname": "pedestal-button", "output": "OnPressed"},
        {"targetname": "cube", "output": "OnPlayerPickup"},
        {"targetname": "faith-plate", "output": "OnCatapulted"},
        {"targetname": "portal-wall-a", "output": "OnStartTouchPortal"},
        {"targetname": "portal-wall-b", "output": "OnStartTouchPortal"},
    ]
}


def test_matches_only_exact_yaml_entity_and_output_pair():
    matcher = TriggerMatcher(MAP_SPEC)

    pressed = matcher.match({
        "event_type": "event",
        "trigger_entity": "floor-button",
        "trigger_function": "OnPressed",
        "life_time": 1.5,
    })
    unpressed = matcher.match({
        "event_type": "event",
        "trigger_entity": "floor-button",
        "trigger_function": "OnUnPressed",
    })
    wrong_button = matcher.match({
        "event_type": "event",
        "trigger_entity": "other-button",
        "trigger_function": "OnPressed",
    })

    assert pressed == ({
        "event_type": "trigger",
        "trigger_entity": "floor-button",
        "trigger_function": "OnPressed",
        "derived_from": "event",
        "life_time": 1.5,
    },)
    assert unpressed == ()
    assert wrong_button == ()


def test_portal_event_uses_private_authoritative_plane_relations():
    event = {
        "event_type": "event",
        "device": "portal",
        "trigger_function": "OnPlacedSuccessfully",
        "portal_color": "blue",
        "private_relations": {
            "placed_on_planes": [
                "portal-wall-a",
                {"targetname": "portal-wall-b", "classname": "pbench_plane"},
                "unlabelled-wall",
            ]
        },
    }

    matches = TriggerMatcher(MAP_SPEC).match(event)

    assert [(item["trigger_entity"], item["trigger_function"]) for item in matches] == [
        ("portal-wall-a", "OnStartTouchPortal"),
        ("portal-wall-b", "OnStartTouchPortal"),
    ]


def test_fizzler_trigger_validates_and_matches_runtime_event(map_spec_raw, write_yaml):
    from pbench.maps.core.map_spec import load_map_spec
    from pbench.maps.core.validate_map_spec import validate_file

    map_spec_raw["entities"]["fizzler"] = {
        "targetname": "fizzler-test",
        "classname": "trigger_portal_cleanser",
    }
    map_spec_raw["triggers"] = [
        {"target": "fizzler", "output": "OnFizzleAllPortals"},
    ]
    path = write_yaml(map_spec_raw)
    assert not [issue for issue in validate_file(path)
                if issue.path.startswith("triggers")]
    spec = load_map_spec(map_spec_raw["map_id"], path=path)
    event = {
        "event_type": "event", "device": "fizzler",
        "trigger_entity": "fizzler-test",
        "trigger_function": "OnFizzleAllPortals",
    }
    matches = TriggerMatcher(spec).match(event)
    assert len(matches) == 1
    assert matches[0]["trigger_function"] == "OnFizzleAllPortals"
    assert TriggerMatcher(spec).match(dict(event, trigger_entity="other-fizzler")) == ()

    # The native engine output is translated before entering the map protocol.
    map_spec_raw["triggers"][0]["output"] = "OnFizzle"
    assert any(issue.severity == "ERROR" and "unsupported output" in issue.message
               for issue in validate_file(write_yaml(map_spec_raw)))


def test_record_derives_each_trigger_once_across_lives():
    record = BenchmarkRecord(map_id="test", map_spec=MAP_SPEC)
    raw = {
        "event_type": "event",
        "device": "pedestal",
        "trigger_entity": "pedestal-button",
        "trigger_function": "OnPressed",
        "life_time": 1.0,
    }

    first = record.apply_event(raw)
    record.apply_event({"event_type": "player_death", "life_time": 2.0})
    second = record.apply_event(dict(raw, life_time=0.5))

    assert len(first["derived_events"]) == 1
    assert second["derived_events"] == ()
    assert record.triggers_across_lives == (("pedestal-button", "OnPressed"),)
    assert [event["event_type"] for event in record.lives[0].events] == [
        "event", "trigger", "player_death"
    ]


def test_saved_session_contains_derived_trigger_once(tmp_path):
    record = BenchmarkRecord(map_id="test")
    record.freeze_map_spec(MAP_SPEC)
    record.apply_event({
        "event_type": "event",
        "trigger_entity": "cube",
        "trigger_function": "OnPlayerPickup",
        "life_time": 0.25,
    })

    path = tmp_path / "events.json"
    record.save_json(path)
    recovered = json.loads(path.read_text(encoding="utf-8"))

    assert recovered["schema_version"] == 4
    assert [event["event_type"] for event in recovered["lives"][0]["events"]] == [
        "event", "trigger"
    ]
    assert recovered["lives"][0]["events"][1]["trigger_entity"] == "cube"


def test_record_rejects_wire_trigger_events():
    record = BenchmarkRecord(map_id="test", map_spec=MAP_SPEC)

    with pytest.raises(ValueError, match="derive them from events"):
        record.apply_event({
            "event_type": "trigger",
            "trigger_entity": "cube",
            "trigger_function": "OnPlayerPickup",
        })
