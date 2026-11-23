"""Completion signals shared by runtime and offline evaluation."""

from collections.abc import Mapping
from typing import Any


def is_exit_door_pass_event(
    event: Mapping[str, Any], map_spec: Mapping[str, Any] | None,
) -> bool:
    """Match a raw player-pass output to the frozen map's declared exit door.

    OnPlayerPass is the current VScript spelling; OnPlayerPassed is accepted
    for recorded producers using that spelling. Other doors and derived
    trigger milestones cannot complete a map.
    """
    if (event.get("event_type") != "event"
            or event.get("trigger_function") not in {"OnPlayerPass", "OnPlayerPassed"}):
        return False
    for entity in (map_spec or {}).get("entities", ()):
        if (entity.get("name") == "exit_door"
                and entity.get("classname") == "prop_testchamber_door"
                and entity.get("targetname")
                and event.get("trigger_entity") == entity["targetname"]
                and (entity.get("entity_index") is None
                     or event.get("trigger_entity_index") == entity["entity_index"])):
            return True
    return False
