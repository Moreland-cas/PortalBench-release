printl("********** PBench Door **********");
IncludeScript("pbench/lib/door_events", getroottable());

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

// Reloading the script must not erase outputs already observed this life.
local previousDoorStates = "Door" in ::PBench && "EntityStates" in ::PBench.Door
    ? ::PBench.Door.EntityStates : {};
if (!("Door" in ::PBench)) {
    ::PBench.Door <- {};
}
else {
    ::PBench.Door = {};
}

::PBench.Door.Predicate <- {};
::PBench.Door.Output <- {};

::PBench.Door.Classname <- "prop_testchamber_door";

::PBench.Device.AttachState(::PBench.Door, "Door", {});

::PBench.Door.EntityDefaults <- {
    opening = false,
    closing = false,
    fully_open = false,
    fully_closed = false,
    player_passed = false,
    player_side = ""
};
::PBench.Door.EntityStates <- previousDoorStates;

::PBench.Door.EnsureEntityState <- function(targetname, classname = "prop_testchamber_door", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Door, targetname, classname, category);
};

::PBench.Door.SetEntityValue <- function(targetname, key, value, classname = "prop_testchamber_door") {
    return ::PBench.Door.SetEntityValueByEnt(targetname, key, value);
};

// World-portal twins share names but have independent states. The handle
// protects against recycled indexes. Runtime resets affect only derived state;
// the map-lifetime output ledger remains authoritative for the physical door.
::PBench.Door.GetEntityState <- function(door) {
    if (typeof door == "string") {
        local name = door;
        door = "MapEntity" in ::PBench ? ::PBench.MapEntity.Resolve(name) : null;
        if (door == null) door = Entities.FindByName(null, name);
    }
    if (door == null || !::PBench.Door.IsDoorEntity(door)) return null;
    local index = ::PBench.Door.GetEntityIndex(door);
    local states = ::PBench.Door.EntityStates;
    if (!(index in states) || states[index].ent != door) {
        local state = { ent = door };
        foreach (key, value in ::PBench.Door.EntityDefaults) state.rawset(key, value);
        states.rawset(index, state);
    }
    local state = states[index];
    local saved = ::PBenchDoorEvents.Ensure(door);
    state.opening = saved.state == "opening";
    state.closing = saved.state == "closing";
    state.fully_open = saved.state == "open";
    state.fully_closed = saved.state == "closed";
    return states[index];
};

::PBench.Door.SetEntityValueByEnt <- function(ent, key, value) {
    local state = ::PBench.Door.GetEntityState(ent);
    if (state == null) return false;
    state.rawset(key, value);
    return true;
};

::PBench.Door.GetEntityValue <- function(door, key, fallback = false) {
    local state = ::PBench.Door.GetEntityState(door);
    return state != null && key in state ? state[key] : fallback;
};

::PBench.Door.IsStateKnown <- function(door) {
    local state = ::PBench.Door.GetEntityState(door);
    return state != null && (state.opening || state.closing
        || state.fully_open || state.fully_closed);
};

::PBench.Door.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Door.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Door.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Door.GetEntityIndex <- function(ent) {
    if (ent == null) {
        return -1;
    }
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.GetIndex(ent);
    }
    try {
        return ent.entindex();
    }
    catch (e) {
    }
    try {
        return ent.GetEntityIndex();
    }
    catch (e2) {
    }
    return -1;
};

::PBench.Door.GetEntityClassname <- function(ent) {
    if (ent == null) {
        return "";
    }
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.GetClassname(ent);
    }
    try {
        return ent.GetClassname();
    }
    catch (e) {
        return "";
    }
};

::PBench.Door.GetEntityName <- function(ent) {
    if (ent == null) {
        return "";
    }
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.GetName(ent);
    }
    try {
        return ent.GetName();
    }
    catch (e) {
        return "";
    }
};

::PBench.Door.GetEntityOrigin <- function(ent) {
    if (ent == null) {
        return null;
    }
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.GetOrigin(ent);
    }
    try {
        return ent.GetOrigin();
    }
    catch (e) {
        return null;
    }
};

::PBench.Door.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Door.Str(
        ::PBench.Door.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Door.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Door.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Door.IsDoorEntity <- function(ent) {
    return ::PBench.Door.GetEntityClassname(ent) == ::PBench.Door.Classname;
};

::PBench.Door.GetPlayer <- function() {
    if ("PlayerView" in ::PBench && "GetPlayer" in ::PBench.PlayerView) {
        return ::PBench.Player.Get();
    }
    try {
        if ("GetPlayer" in getroottable()) {
            return GetPlayer();
        }
    }
    catch (e) {
    }
    try {
        return Entities.FindByClassname(null, "player");
    }
    catch (e2) {
    }
    return null;
};

::PBench.Door.GetPlayerSide <- function(door, playerEnt = null) {
    if (playerEnt == null) {
        playerEnt = ::PBench.Door.GetPlayer();
    }
    local doorOrigin = ::PBench.Door.GetEntityOrigin(door);
    local playerOrigin = ::PBench.Door.GetEntityOrigin(playerEnt);
    if (door == null || playerEnt == null
        || doorOrigin == null || playerOrigin == null) {
        return null;
    }

    local product = null;
    try {
        product = door.GetForwardVector().Dot(playerOrigin - doorOrigin);
    }
    catch (e) {
        return null;
    }

    if (product < 0) {
        return "back";
    }
    return "front";
};


::PBench.Door.Output.PrintPlayerPassEvent <- function(door, playerEnt, playerSide) {
    ::PBench.Device.PrintOutputEvent("door", "OnPlayerPass", door);
};

::PBench.Door.Output.RefreshDynamicCarryables <- function() {
    if ("Cube" in ::PBench
        && "Output" in ::PBench.Cube
        && "RefreshTracking" in ::PBench.Cube.Output) {
        ::PBench.Cube.Output.RefreshTracking(false);
    }
    if ("MonsterBox" in ::PBench
        && "Output" in ::PBench.MonsterBox
        && "RefreshTracking" in ::PBench.MonsterBox.Output) {
        ::PBench.MonsterBox.Output.RefreshTracking(false);
    }
    if ("Turret" in ::PBench
        && "Output" in ::PBench.Turret
        && "RefreshTracking" in ::PBench.Turret.Output) {
        ::PBench.Turret.Output.RefreshTracking(false);
    }
};

::PBench.Door.Output.OnPlayerPass <- function(door, playerEnt, playerSide) {
    ::PBench.Door.SetEntityValueByEnt(door, "player_side", playerSide);
    ::PBench.Door.SetEntityValueByEnt(door, "player_passed", true);
    ::PBench.Door.Output.RefreshDynamicCarryables();
    ::PBench.Door.Output.PrintPlayerPassEvent(door, playerEnt, playerSide);
    if ("Completion" in ::PBench) ::PBench.Completion.OnDoorPass(door);
};

::PBench.Door.Output.CheckPlayerPass <- function(door) {
    local playerEnt = ::PBench.Door.GetPlayer();
    if (door == null || playerEnt == null) {
        return false;
    }

    local playerSide = ::PBench.Door.GetPlayerSide(door, playerEnt);
    if (playerSide != "back") {
        return false;
    }

    ::PBench.Door.Output.OnPlayerPass(door, playerEnt, playerSide);
    return true;
};

::PBench.Door.Output.OnFullyOpen <- function(door = null) {
    ::PBench.Device.PrintOutputEvent("door", "OnFullyOpen", door);
};

::PBench.Door.Output.OnFullyClosed <- function(door = null) {
    ::PBench.Device.PrintOutputEvent("door", "OnFullyClosed", door);
    ::PBench.Door.Output.CheckPlayerPass(door);
};

::PBench.Door.Output.Setup <- function(verbose = true) {
    local count = ::PBenchDoorEvents.Setup();
    if (verbose) printl("PBench door trigger connected: " + count + " new doors");
    return count;
};

::PBench.Door.Predicate.IsOpening <- function(door) {
    return ::PBench.Door.GetEntityValue(door, "opening");
};

::PBench.Door.Predicate.IsClosing <- function(door) {
    return ::PBench.Door.GetEntityValue(door, "closing");
};

::PBench.Door.Predicate.IsFullyOpen <- function(door) {
    return ::PBench.Door.GetEntityValue(door, "fully_open");
};

::PBench.Door.Predicate.IsFullyClosed <- function(door) {
    return ::PBench.Door.GetEntityValue(door, "fully_closed");
};

::PBench.Door.Predicate.HasPlayerPassed <- function(door) {
    return ::PBench.Door.GetEntityValue(door, "player_passed");
};

::PBench.Door.Predicate.PrintBoolPredicate <- function(printId, result, door) {
    local extra = "\"result\":" + ::PBench.Door.BoolJson(result);
    extra += ",\"door_entity\":" + ::PBench.Door.EntityToJson(door);
    extra += ",\"predicate_name\":" + ::PBench.Door.Str(printId);
    extra += ",\"predicate_entity\":"
        + ::PBench.Door.Str(::PBench.Door.GetEntityName(door));
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Door.Predicate.PrintIsFullyOpen <- function(door) {
    ::PBench.Door.Predicate.PrintBoolPredicate(
        "PrintIsFullyOpen",
        ::PBench.Door.Predicate.IsFullyOpen(door),
        door);
};

::PBench.Door.Predicate.PrintIsFullyClosed <- function(door) {
    ::PBench.Door.Predicate.PrintBoolPredicate(
        "PrintIsFullyClosed",
        ::PBench.Door.Predicate.IsFullyClosed(door),
        door);
};

::PBench.Door.Predicate.PrintHasPlayerPassed <- function(door) {
    ::PBench.Door.Predicate.PrintBoolPredicate(
        "PrintHasPlayerPassed",
        ::PBench.Door.Predicate.HasPlayerPassed(door),
        door);
};

::PBench.Door.PrintDoors <- function() {
    local count = 0;
    local door = null;

    while ((door = Entities.FindByClassname(
        door,
        ::PBench.Door.Classname)) != null) {
            printl("PBench door: present entity_index="
                + ::PBench.Door.GetEntityIndex(door)
                + " classname=" + ::PBench.Door.GetEntityClassname(door)
                + " origin="
                + ::PBench.Door.VectorStr(::PBench.Door.GetEntityOrigin(door)));
        count += 1;
    }

    printl("PBench door: count = " + count);
};

::PBench.Door.Help <- function() {
    printl("PBench door device loaded.");
    printl("Try:");
    printl("script PBench.Door.PrintDoors()");
};

::PBench.Door.Output.Setup();
::PBench.Door.Help();

printl("********** PBench Door **********");
