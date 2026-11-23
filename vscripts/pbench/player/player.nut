printl("********** PBench Player **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}
if (!("Player" in ::PBench)) {
    ::PBench.Player <- {};
}
if (!("ReadyEventTimer" in ::PBench.Player)) {
    ::PBench.Player.ReadyEventTimer <- null;
}
if (!("ReadyEventStartedAt" in ::PBench.Player)) {
    ::PBench.Player.ReadyEventStartedAt <- -1.0;
}
if (!("ReadyEventTimeout" in ::PBench.Player)) {
    ::PBench.Player.ReadyEventTimeout <- 5.0;
}

::PBench.Player.GetEntityIndex <- function(ent) {
    if (ent == null) {
        return -1;
    }
    try {
        return ent.entindex();
    }
    catch (e) {
        try {
            return ent.GetEntityIndex();
        }
        catch (e2) {
            return -1;
        }
    }
};

::PBench.Player.IsValid <- function(ent) {
    if (ent == null) {
        return false;
    }
    try {
        if (!ent.IsValid()) {
            return false;
        }
    }
    catch (e) {
        return false;
    }
    try {
        if (ent.GetClassname() != "player") {
            return false;
        }
    }
    catch (e2) {
        return false;
    }
    return ::PBench.Player.GetEntityIndex(ent) >= 0;
};

::PBench.Player.Get <- function() {
    try {
        if ("GetPlayer" in getroottable()) {
            local ent = GetPlayer();
            if (::PBench.Player.IsValid(ent)) {
                return ent;
            }
        }
    }
    catch (e) {
    }
    try {
        if ("player" in getroottable() && ::PBench.Player.IsValid(player)) {
            return player;
        }
    }
    catch (e2) {
    }
    try {
        local ent = Entities.FindByClassname(null, "player");
        if (::PBench.Player.IsValid(ent)) {
            return ent;
        }
    }
    catch (e3) {
    }
    return null;
};

::PBench.Player.IsReady <- function() {
    return ::PBench.Player.Get() != null;
};

// The agent-perspective view over the carryable device states. The held
// flags themselves are event-driven and belong to the device scripts
// (OnPlayerPickup / OnPhysGunDrop wiring), so no second copy of the state
// lives here -- this aggregation only refreshes each device's tracking and
// returns the first currently-held carryable in a fixed order.
::PBench.Player.GetHeldEntity <- function() {
    local refreshOrder = ["Cube", "MonsterBox", "Turret"];
    foreach (deviceName in refreshOrder) {
        if (!(deviceName in ::PBench)) {
            continue;
        }
        local device = ::PBench[deviceName];
        if ("Output" in device && "RefreshTracking" in device.Output) {
            try {
                device.Output.RefreshTracking(false);
            }
            catch (e) {
            }
        }
    }

    foreach (deviceName in refreshOrder) {
        if (!(deviceName in ::PBench)) {
            continue;
        }
        local device = ::PBench[deviceName];
        if (!("Predicate" in device) || !("GetHeldEntity" in device.Predicate)) {
            continue;
        }
        local held = device.Predicate.GetHeldEntity(null);
        if (held != null) {
            return held;
        }
    }
    return null;
};

::PBench.Player.StatusJson <- function() {
    local ent = ::PBench.Player.Get();
    local json = "{\"player_found\":" + (ent != null ? "true" : "false");
    json += ",\"player_entity_index\":" + ::PBench.Player.GetEntityIndex(ent);
    local name = "";
    if (ent != null) {
        try {
            name = ent.GetName();
        }
        catch (e) {
        }
    }
    if ("Json" in ::PBench && "String" in ::PBench.Json) {
        json += ",\"player_name\":" + ::PBench.Json.String(name);
    }
    else {
        json += ",\"player_name\":\"\"";
    }
    json += "}";
    return json;
};

::PBench.Player.EmitReadyEvent <- function(eventType) {
    ::PBench.PrintEvent(
        eventType,
        "\"status\":" + ::PBench.Player.StatusJson());
};

::PBench.Player.StopReadyEventLoop <- function() {
    if (::PBench.Player.ReadyEventTimer == null) {
        return false;
    }
    try {
        ::PBench.Player.ReadyEventTimer.Destroy();
    }
    catch (e) {
    }
    ::PBench.Player.ReadyEventTimer = null;
    ::PBench.Player.ReadyEventStartedAt = -1.0;
    ::PBench.Player.ReadyEventTimeout = 5.0;
    return true;
};

::PBench.Player.StartReadyEventLoop <- function(timeout = 5.0, interval = 0.1) {
    ::PBench.Player.StopReadyEventLoop();

    if (::PBench.Player.IsReady()) {
        ::PBench.Player.EmitReadyEvent("player_ready");
        return true;
    }

    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        ::PBench.Player.EmitReadyEvent("player_timeout");
        return false;
    }

    ::PBench.Player.ReadyEventStartedAt = Time();
    ::PBench.Player.ReadyEventTimeout = timeout;
    ::PBench.Player.ReadyEventTimer = ppmod.interval(function() {
        ::PBench.Player.ReadyEventTick();
    }, interval, "pbench_player_ready_event");
    return true;
};

::PBench.Player.ReadyEventTick <- function() {
    if (::PBench.Player.IsReady()) {
        ::PBench.Player.StopReadyEventLoop();
        ::PBench.Player.EmitReadyEvent("player_ready");
        return;
    }

    if (::PBench.Player.ReadyEventStartedAt >= 0.0
        && Time() - ::PBench.Player.ReadyEventStartedAt
            > ::PBench.Player.ReadyEventTimeout) {
        ::PBench.Player.StopReadyEventLoop();
        ::PBench.Player.EmitReadyEvent("player_timeout");
    }
};

::PBench.PlayerLoaded <- true;

printl("********** PBench Player **********");
