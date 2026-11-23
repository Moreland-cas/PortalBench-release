printl("********** PBench MapLoader **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("MapLoader" in ::PBench)) {
    ::PBench.MapLoader <- {};
}
else {
    // Stop the old loops before replacing the table that owns their handles.
    if ("StopTickLoop" in ::PBench.MapLoader) {
        ::PBench.MapLoader.StopTickLoop();
    }
    if ("StopPlayerViewReadyLoop" in ::PBench.MapLoader) {
        ::PBench.MapLoader.StopPlayerViewReadyLoop();
    }
    ::PBench.MapLoader = {};
}

::PBench.MapLoader.DebugEvents <- false;
::PBench.MapLoader.TickTimer <- null;
::PBench.MapLoader.TickInterval <- 0.1;
::PBench.MapLoader.PlayerViewReadyTimer <- null;
::PBench.MapLoader.PlayerViewReadyInterval <- 0.1;
::PBench.MapLoader.PlayerViewReadyTimeout <- 10.0;
::PBench.MapLoader.PlayerViewReadyStartedAt <- -1.0;
::PBench.MapLoader.EntranceDoorTriggerDistance <- 128.0;
::PBench.MapLoader.EntranceDoorOpenRequested <- false;
::PBench.MapLoader.SpecRegistered <- false;

::PBench.MapLoader.SendConsoleCommand <- function(command) {
    if ("Utils" in ::PBench && "SendConsoleCommand" in ::PBench.Utils) {
        return ::PBench.Utils.SendConsoleCommand(command);
    }

    try {
        if ("SendToConsole" in getroottable()) {
            SendToConsole(command);
            return true;
        }
    }
    catch (e) {
        printl("PBench map_loader warning: SendToConsole failed: " + e);
    }
    return false;
};

::PBench.MapLoader.ShowEntityDebug <- function(targetname) {
    if (targetname == null || targetname == "") {
        return false;
    }

    ::PBench.MapLoader.SendConsoleCommand("sv_cheats 1");
    ::PBench.MapLoader.SendConsoleCommand("developer 1");
    ::PBench.MapLoader.SendConsoleCommand("ent_bbox " + targetname);
    ::PBench.MapLoader.SendConsoleCommand("ent_text " + targetname);
    return true;
};

::PBench.MapLoader.SpawnCustomEntity <- function(targetname, classname) {
    if (classname == "pbench_plane") {
        if (!("Plane" in ::PBench) || !::PBench.Plane.Has(targetname)) {
            printl("PBench map_loader warning: plane not defined: " + targetname);
            return false;
        }
        ::PBench.Plane.EnsureEntityState(targetname, classname, "geometry");
        return true;
    }
    else if (classname == "pbench_volume") {
        if (!("Volume" in ::PBench) || !::PBench.Volume.Has(targetname)) {
            printl("PBench map_loader warning: volume not defined: " + targetname);
            return false;
        }
        ::PBench.Volume.RefreshState(targetname);
        return true;
    }
    return false;
};

::PBench.MapLoader.RegisterSeenSpec <- function(seenSpec) {
    if (seenSpec == null
        || typeof seenSpec != "table"
        || !("targetname" in seenSpec)
        || seenSpec.targetname == "") {
        printl("PBench map_loader warning: invalid seen spec.");
        return false;
    }

    local id = seenSpec.targetname;
    if ("id" in seenSpec) {
        id = seenSpec.id;
    }
    local classname = "";
    if ("MapEntity" in ::PBench && "GetClass" in ::PBench.MapEntity) {
        classname = ::PBench.MapEntity.GetClass(seenSpec.targetname);
    }
    if ("classname" in seenSpec) {
        classname = seenSpec.classname;
    }
    local entityIndex = null;
    if ("entity_index" in seenSpec) {
        entityIndex = seenSpec.entity_index;
    }
    local category = (classname == "pbench_plane" || classname == "pbench_volume")
        ? "geometry" : "entity";
    ::PBench.MapEntity.Register(seenSpec.targetname, classname, category, entityIndex);
    ::PBench.Seen.RegisterEntity(id, seenSpec.targetname, classname, entityIndex);
    if (::PBench.MapLoader.DebugEvents) {
        printl("PBench map_loader debug: registered seen"
            + " id=" + id
            + " targetname=" + seenSpec.targetname
            + " classname=" + classname);
    }
    return true;
};

::PBench.MapLoader.RegisterSeenGateSpec <- function(gateSpec) {
    if (!("Seen" in ::PBench) || !("SetGate" in ::PBench.Seen)) {
        printl("PBench map_loader warning: seen module is not loaded.");
        return false;
    }
    return ::PBench.Seen.SetGate(gateSpec);
};

::PBench.MapLoader.RegisterEntityClassSpec <- function(entitySpec) {
    if (entitySpec == null
        || typeof entitySpec != "table"
        || !("targetname" in entitySpec)
        || !("classname" in entitySpec)
        || entitySpec.targetname == ""
        || entitySpec.classname == "") {
        printl("PBench map_loader warning: invalid entity spec.");
        return false;
    }
    if ("Completion" in ::PBench) ::PBench.Completion.RegisterEntity(entitySpec);
    if ("MapEntity" in ::PBench && "Register" in ::PBench.MapEntity) {
        ::PBench.MapEntity.Register(
            entitySpec.targetname,
            entitySpec.classname,
            "entity",
            "entity_index" in entitySpec ? entitySpec.entity_index : null);
        if ("geometry_policy" in entitySpec) {
            ::PBench.MapEntity.GetRecord(entitySpec.targetname).rawset(
                "geometry_policy", entitySpec.geometry_policy);
        }
    }
    if ("active_when" in entitySpec
        && "Gating" in ::PBench
        && "Register" in ::PBench.Gating) {
        ::PBench.Gating.Register(entitySpec.targetname, entitySpec.active_when);
    }
    return true;
};

::PBench.MapLoader.RegisterGeometrySpec <- function(
    geometrySpec,
    debug = ::PBench.MapLoader.DebugEvents) {
    if (geometrySpec == null
        || typeof geometrySpec != "table"
        || !("targetname" in geometrySpec)
        || !("classname" in geometrySpec)
        || geometrySpec.targetname == ""
        || geometrySpec.classname == "") {
        printl("PBench map_loader warning: invalid geometry spec.");
        return false;
    }

    local targetname = "" + geometrySpec.targetname;
    local classname = "" + geometrySpec.classname;
    if ("MapEntity" in ::PBench && "Register" in ::PBench.MapEntity) {
        ::PBench.MapEntity.Register(targetname, classname, "geometry");
    }
    if ("active_when" in geometrySpec
        && "Gating" in ::PBench
        && "Register" in ::PBench.Gating) {
        ::PBench.Gating.Register(targetname, geometrySpec.active_when);
    }

    local itemDebug = debug;
    if (typeof geometrySpec == "table" && "debug" in geometrySpec) {
        itemDebug = geometrySpec.debug;
    }

    if (classname == "pbench_plane") {
        if (!("Plane" in ::PBench)) {
            printl("PBench map_loader warning: pbench/device/plane is not loaded.");
            return false;
        }
        local thickness = ::PBench.Plane.DefaultThickness;
        if (typeof geometrySpec == "table" && "thickness" in geometrySpec) {
            thickness = geometrySpec.thickness;
        }
        ::PBench.Plane.Register(
            targetname,
            geometrySpec.corner,
            geometrySpec.u_corner,
            geometrySpec.v_corner,
            thickness,
            itemDebug);
        return ::PBench.MapLoader.SpawnCustomEntity(targetname, classname);
    }

    if (classname == "pbench_volume") {
        if (!("Volume" in ::PBench)) {
            printl("PBench map_loader warning: pbench/device/volume is not loaded.");
            return false;
        }
        ::PBench.Volume.Register(
            targetname,
            geometrySpec.corner,
            geometrySpec.u_corner,
            geometrySpec.v_corner,
            geometrySpec.w_corner,
            itemDebug);
        return ::PBench.MapLoader.SpawnCustomEntity(targetname, classname);
    }

    printl("PBench map_loader warning: unsupported geometry classname: "
        + classname);
    return false;
};

::PBench.MapLoader.StopTickLoop <- function() {
    if (::PBench.MapLoader.TickTimer == null) {
        return false;
    }

    try {
        ::PBench.MapLoader.TickTimer.Destroy();
    }
    catch (e) {
    }
    ::PBench.MapLoader.TickTimer = null;
    return true;
};

::PBench.MapLoader.StopPlayerViewReadyLoop <- function() {
    if (::PBench.MapLoader.PlayerViewReadyTimer == null) {
        return false;
    }

    try {
        ::PBench.MapLoader.PlayerViewReadyTimer.Destroy();
    }
    catch (e) {
    }
    ::PBench.MapLoader.PlayerViewReadyTimer = null;
    ::PBench.MapLoader.PlayerViewReadyStartedAt = -1.0;
    return true;
};

::PBench.MapLoader.StartTickLoop <- function(interval = ::PBench.MapLoader.TickInterval) {
    ::PBench.MapLoader.StopTickLoop();

    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        printl("PBench map_loader warning: ppmod.interval is not available; call PBench.MapLoader.Tick() manually.");
        return false;
    }

    ::PBench.MapLoader.TickInterval = interval;
    ::PBench.MapLoader.TickTimer = ppmod.interval(function() {
        ::PBench.MapLoader.Tick();
    }, interval, "pbench_map_loader_tick");

    if (::PBench.MapLoader.DebugEvents) {
        printl("PBench map_loader debug: tick loop started interval=" + interval);
    }
    return true;
};

::PBench.MapLoader.IsPlayerViewReady <- function() {
    if (!("PlayerView" in ::PBench)
        || !("IsReady" in ::PBench.PlayerView)) {
        return true;
    }
    return ::PBench.PlayerView.IsReady();
};

::PBench.MapLoader.StartRuntime <- function(
    interval = ::PBench.MapLoader.TickInterval) {
    if (!::PBench.MapLoader.IsPlayerViewReady()) {
        printl("PBench map_loader error: cannot start runtime before player view is ready.");
        return false;
    }
    if (!("Runtime" in ::PBench) || !("Tick" in ::PBench.Runtime)) {
        printl("PBench map_loader error: runtime tick is unavailable.");
        return false;
    }

    // Sample the fully registered initial state synchronously.  Merely
    // creating an interval does not prove that its first callback has run.
    if (!::PBench.MapLoader.Tick()) {
        printl("PBench map_loader error: initial runtime tick failed.");
        return false;
    }
    if (!::PBench.MapLoader.StartTickLoop(interval)) {
        printl("PBench map_loader error: periodic tick loop failed to start.");
        return false;
    }
    return true;
};

::PBench.MapLoader.OpenEntranceDoorWhenPlayerNear <- function() {
    if (::PBench.MapLoader.EntranceDoorOpenRequested) {
        return false;
    }

    local playerEnt = ::PBench.Player.Get();
    local entranceDoor = Entities.FindByName(null, "@entrance_door");
    if (playerEnt == null || entranceDoor == null) {
        return false;
    }

    local offset = playerEnt.GetOrigin() - entranceDoor.GetOrigin();
    local triggerDistance = ::PBench.MapLoader.EntranceDoorTriggerDistance;
    if (offset.Dot(offset) > triggerDistance * triggerDistance) {
        return false;
    }

    // Latch before firing so adjacent ticks cannot retrigger the map relay.
    ::PBench.MapLoader.EntranceDoorOpenRequested = true;
    EntFire("@entrance_door_open_rl", "Trigger", "", 0.0, playerEnt);
    return true;
};

::PBench.MapLoader.StartRuntimeWhenPlayerViewReady <- function(
    interval = ::PBench.MapLoader.TickInterval) {
    ::PBench.MapLoader.StopTickLoop();
    ::PBench.MapLoader.StopPlayerViewReadyLoop();
    ::PBench.MapLoader.TickInterval = interval;

    if ("PlayerView" in ::PBench && "Ensure" in ::PBench.PlayerView) {
        ::PBench.PlayerView.Ensure();
    }

    if (::PBench.MapLoader.IsPlayerViewReady()) {
        return ::PBench.Bootstrap.CompleteRuntimeInit();
    }

    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        printl("PBench map_loader warning: ppmod.interval is not available; cannot wait for player view.");
        return false;
    }

    ::PBench.MapLoader.PlayerViewReadyStartedAt = Time();
    ::PBench.MapLoader.PlayerViewReadyTimer = ppmod.interval(function() {
        if ("PlayerView" in ::PBench && "Ensure" in ::PBench.PlayerView) {
            ::PBench.PlayerView.Ensure();
        }
        if (::PBench.MapLoader.IsPlayerViewReady()) {
            ::PBench.MapLoader.StopPlayerViewReadyLoop();
            if (::PBench.Bootstrap.CompleteRuntimeInit()) {
                printl("PBench map_loader: player view ready; runtime started.");
            }
            return;
        }

        if (::PBench.MapLoader.PlayerViewReadyStartedAt >= 0.0
            && Time() - ::PBench.MapLoader.PlayerViewReadyStartedAt
                > ::PBench.MapLoader.PlayerViewReadyTimeout) {
            ::PBench.MapLoader.StopPlayerViewReadyLoop();
            printl("PBench map_loader warning: player view not ready; tick loop not started.");
        }
    }, ::PBench.MapLoader.PlayerViewReadyInterval, "pbench_map_loader_player_view_ready");

    printl("PBench map_loader: waiting for player view before tick loop.");
    return true;
};

::PBench.MapLoader.BeginSpec <- function(
    mapId,
    tickInterval = ::PBench.MapLoader.TickInterval,
    debug = false) {
    if (!("Runtime" in ::PBench)
        || !("Seen" in ::PBench)
        || !("MapEntity" in ::PBench)) {
        printl("PBench map_loader error: runtime/seen/map_entity is not loaded.");
        return false;
    }

    ::PBench.MapLoader.DebugEvents = debug;
    ::PBench.MapLoader.TickInterval = tickInterval;
    ::PBench.MapLoader.SpecRegistered = false;
    ::PBench.MapLoader.EntranceDoorOpenRequested = false;
    ::PBench.MapLoader.StopTickLoop();
    ::PBench.MapLoader.StopPlayerViewReadyLoop();
    ::PBench.Runtime.DebugEvents = debug;
    ::PBench.Seen.DebugEvents = debug;
    if ("Volume" in ::PBench && "DebugEvents" in ::PBench.Volume) {
        ::PBench.Volume.DebugEvents = debug;
    }

    ::PBench.Runtime.ResetAll(mapId);
    if ("Device" in ::PBench && "ResetStates" in ::PBench.Device) {
        ::PBench.Device.ResetStates();
    }
    if ("Device" in ::PBench && "ResetEntityStates" in ::PBench.Device) {
        ::PBench.Device.ResetEntityStates();
    }
    if ("Volume" in ::PBench && "ResetStates" in ::PBench.Volume) {
        ::PBench.Volume.ResetStates();
    }
    ::PBench.MapEntity.Reset();
    if ("PlayerView" in ::PBench && "Reset" in ::PBench.PlayerView) {
        ::PBench.PlayerView.Reset();
    }

    return true;
};

::PBench.MapLoader.FinishSpec <- function() {
    // Older chamber specs omit the standard spawn-side airlock.
    local airlock = Entities.FindByName(null, "@entrance_airlock_door");
    if (airlock != null && ::PBench.MapEntity.GetRecord("@entrance_airlock_door") == null) {
        ::PBench.MapEntity.Register("@entrance_airlock_door", "prop_testchamber_door");
    }
    ::PBench.MapEntity.BindAll();
    if ("Gating" in ::PBench && "Bind" in ::PBench.Gating) {
        ::PBench.Gating.Bind();
    }
    ::PBench.MapLoader.SpecRegistered = true;
    local mapId = "";
    if ("Runtime" in ::PBench && "MapId" in ::PBench.Runtime) {
        mapId = ::PBench.Runtime.MapId;
    }
    printl("PBench map_loader registered spec: " + mapId);
    return true;
};

::PBench.MapLoader.RegisterProgressSpec <- function(progressSpec) {
    if (!("Progress" in ::PBench) || !("RegisterSpec" in ::PBench.Progress)) {
        printl("PBench map_loader warning: progress module is not loaded.");
        return false;
    }
    return ::PBench.Progress.RegisterSpec(progressSpec);
};

::PBench.MapLoader.RegisterSpec <- function(spec) {
    local mapId = "";
    if ("map_id" in spec) {
        mapId = spec.map_id;
    }
    local debug = false;
    if ("debug" in spec) {
        debug = spec.debug;
    }
    local tickInterval = ("tick_interval" in spec)
        ? spec.tick_interval
        : ::PBench.MapLoader.TickInterval;

    if (!::PBench.MapLoader.BeginSpec(mapId, tickInterval, debug)) {
        return false;
    }

    if ("entities" in spec) {
        foreach (entitySpec in spec.entities) {
            ::PBench.MapLoader.RegisterEntityClassSpec(entitySpec);
        }
    }

    if ("geometry" in spec) {
        foreach (geometrySpec in spec.geometry) {
            ::PBench.MapLoader.RegisterGeometrySpec(geometrySpec, debug);
        }
    }

    if ("seen" in spec) {
        foreach (seenSpec in spec.seen) {
            ::PBench.MapLoader.RegisterSeenSpec(seenSpec);
        }
    }

    if ("seen_gate" in spec) {
        ::PBench.MapLoader.RegisterSeenGateSpec(spec.seen_gate);
    }

    if ("progress" in spec) {
        foreach (progressSpec in spec.progress) {
            ::PBench.MapLoader.RegisterProgressSpec(progressSpec);
        }
    }

    return ::PBench.MapLoader.FinishSpec();
};

::PBench.MapLoader.Tick <- function() {
    ::PBench.MapLoader.OpenEntranceDoorWhenPlayerNear();
    if ("Runtime" in ::PBench) {
        return ::PBench.Runtime.Tick();
    }
    return false;
};

printl("PBench map_loader loaded.");
printl("********** PBench MapLoader **********");
