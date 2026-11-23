import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.env.console.parser import (
    PBENCH_EVENT_BEGIN, PBENCH_EVENT_END,
)


def frame(event):
    return PBENCH_EVENT_BEGIN + json.dumps(event) + PBENCH_EVENT_END


SEEN = {"event_type": "seen", "seen_entity": "cube", "life_time": 0.0}


def test_agent_observation_hides_derived_trigger_but_keeps_record():
    raw_event = {
        "event_type": "event",
        "device": "portal",
        "trigger_function": "OnPlacedSuccessfully",
        "portal_color": "blue",
        "private_relations": {"placed_on_planes": ["private-plane"]},
        "life_time": 0.0,
    }
    chunks = iter([frame(raw_event), frame(SEEN)])
    batches = iter([[dict(raw_event)], [dict(SEEN)]])
    commands = []
    console = SimpleNamespace(poll_raw_text=lambda: next(chunks),
                              poll_events=lambda: next(batches),
                              command=commands.append)
    runtime = SimpleNamespace(console=console, capture_rgb=lambda: None)
    env = PortalBenchEnv(runtime, PortalBenchEnvConfig(Path("unused")), None)
    env.record = BenchmarkRecord(map_id="test", map_spec={"triggers": [{
        "targetname": "private-plane", "output": "OnStartTouchPortal"
    }]})
    env.lifecycle = object()
    for _ in range(2):
        observation = env.observe(agent_step=0, env_step=0, elapsed_seconds=0.0,
                                  remaining_seconds=60.0, game_time_seconds=0.0)
        assert all(event["event_type"] != "trigger" for event in observation.new_events)
    assert commands == ["script PBench.Seen.Tick()"] * 2
    assert observation.seen_objects == ("cube",)
    assert observation.new_events[0]["event_type"] == "seen"
    assert env.record.triggers_across_lives == (
        ("private-plane", "OnStartTouchPortal"),
    )


def test_vscript_event_payload_and_first_interaction_contract():
    root = Path(__file__).parents[2] / "vscripts/pbench"
    owned_scripts = [path for path in root.rglob("*.nut") if "third_party" not in path.parts]
    assert not any(".Trigger" in path.read_text(encoding="utf-8") for path in owned_scripts)
    assert not any('"Trigger" in ::PBench' in path.read_text(encoding="utf-8") for path in owned_scripts)
    portal = (root / "device/portal.nut").read_text(encoding="utf-8")
    placed = portal.split("::PBench.Portal.Output.OnPlaced <- function", 1)[1].split(
        "::PBench.Portal.Output.Setup", 1)[0]
    assert "PortalInfoExtra(" not in placed
    assert 'local extra = "\\\"portal_color\\\":"' in placed
    assert "Segmentation.InstanceUid(portal)" in placed
    assert "trigger_entity_index" in placed
    assert "trigger_prop_class" in placed
    assert '\\"private_relations\\"' in placed
    assert '\\"placed_on_planes\\"' in placed
    assert "PrintPortalStartTriggers" not in placed
    registry = (root / "device/registry.nut").read_text(encoding="utf-8")
    output_event = registry.split(
        "::PBench.Device.PrintOutputEvent <- function", 1
    )[1].split("};", 1)[0]
    assert "Segmentation.InstanceUid(ent)" in output_event
    assert "instance_uid" in output_event
    assert "trigger_entity_index" in output_event
    assert "trigger_prop_class" in output_event
    assert "PrintDeviceEvents" not in output_event
    loader = (root / "map/loader.nut").read_text(encoding="utf-8")
    assert "PrintTriggerOnce" not in loader
    assert "TriggerDone" not in loader
    assert "ConnectTrigger" not in loader
    turret = (root / "device/turret.nut").read_text(encoding="utf-8")
    death_event = turret.split(
        "::PBench.Turret.Output.PrintDeathEvent <- function", 1
    )[1].split("};", 1)[0]
    assert "PrintDeviceEvents" not in death_event
    for output in ("OnDamaged", "OnDeploy", "OnRetire", "OnTipped", "OnPainted"):
        assert f'PrintOutputEvent("turret", "{output}"' not in turret
