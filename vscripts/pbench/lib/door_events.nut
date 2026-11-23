// Map-lifetime output ledger. This module deliberately does not load PBench.
// A new map creates a new VM; bootstrap/reset and IncludeScript do not clear it.
if (!("PBenchDoorEvents" in getroottable())) {
    ::PBenchDoorEvents <- { States = {} };
}

::PBenchDoorEvents.Ensure <- function(door) {
    local index = door.entindex();
    if (!(index in ::PBenchDoorEvents.States)
        || ::PBenchDoorEvents.States[index].ent != door) {
        ::PBenchDoorEvents.States.rawset(index, {
            ent = door, state = "unknown", event_count = 0, observed_at = null
        });
    }
    return ::PBenchDoorEvents.States[index];
};

::PBenchDoorEvents.Record <- function(door, output) {
    local states = {
        OnOpen = "opening", OnClose = "closing",
        OnFullyOpen = "open", OnFullyClosed = "closed"
    };
    if (door == null || !(output in states)) return false;
    local entry = ::PBenchDoorEvents.Ensure(door);
    entry.state = states[output];
    entry.event_count += 1;
    entry.observed_at = Time();
    // Before bootstrap, record only. Afterwards the same callback also drives
    // benchmark events and player-pass detection, without another output hook.
    if ("PBench" in getroottable() && "Door" in ::PBench
        && "Output" in ::PBench.Door && output in ::PBench.Door.Output) {
        ::PBench.Door.Output[output](door);
    }
    return true;
};

::PBenchDoorEvents.Setup <- function() {
    local count = 0;
    local door = null;
    while ((door = Entities.FindByClassname(door, "prop_testchamber_door")) != null) {
        ::PBenchDoorEvents.Ensure(door);
        door.ValidateScriptScope();
        local scope = door.GetScriptScope();
        if ("PBenchDoorEventsTracked" in scope) continue;
        foreach (output in ["OnOpen", "OnClose", "OnFullyOpen", "OnFullyClosed"]) {
            local code = "PBenchDoorEvents.Record(caller,\"" + output + "\")";
            door.__KeyValueFromString(output,
                "worldspawn\x1BRunScriptCode\x1B" + code + "\x1B" + "0" + "\x1B" + "-1");
        }
        scope.PBenchDoorEventsTracked <- true;
        count += 1;
    }
    return count;
};
