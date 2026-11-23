if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Bootstrap" in ::PBench)) {
    ::PBench.Bootstrap <- {};
}
else {
    ::PBench.Bootstrap = {};
}

::PBench.Bootstrap.Scripts <- [
    "pbench/protocol",
    "pbench/core",
    "pbench/lib/source_entity",
    "pbench/third_party/ppmod",
    "pbench/third_party/PCapture",
    "pbench/player/player",
    "pbench/player/player_view",
    "pbench/player/player_death",
    "pbench/lib/visibility",
    "pbench/lib/console",
    "pbench/lib/label",
    "pbench/control/api",
    "pbench/runtime",
    "pbench/player/pose_trace",
    "pbench/task/effort",
    "pbench/task/seen",
    "pbench/device/registry",
    "pbench/map/entity_registry",
    "pbench/task/predicate_expr",
    "pbench/task/gating",
    "pbench/task/progress",
    "pbench/task/completion",
    "pbench/map/loader",
    "pbench/device/plane",
    "pbench/device/volume",
    "pbench/device/cube",
    "pbench/device/monster_box",
    "pbench/device/button",
    "pbench/device/pedestal",
    "pbench/device/catapult",
    "pbench/device/laser",
    "pbench/device/turret",
    "pbench/device/fizzler",
    "pbench/device/door",
    "pbench/device/portal",
];

::PBench.Bootstrap.Verbose <- false;
::PBench.Bootstrap.SuppressModuleOutput <- true;
::PBench.Bootstrap.EventBegin <- "__PBENCH_EVENT_JSON_BEGIN__";
::PBench.Bootstrap.EventEnd <- "__PBENCH_EVENT_JSON_END__";
::PBench.Bootstrap.CurrentInit <- {
    map_id = "",
    setup_player_death = true,
    player_death_connections = 0,
    time_limit_seconds = 300.0,
    initial_play_time_seconds = 0.0
};

::PBench.Bootstrap.Log <- function(level, message) {
    if ("Log" in ::PBench && "Write" in ::PBench.Log) {
        ::PBench.Log.Write(level, "bootstrap: " + message);
        return;
    }
    if (level == "error" || level == "warn" || ::PBench.Bootstrap.Verbose) {
        printl("PBench " + level + ": bootstrap: " + message);
    }
};

::PBench.Bootstrap.ShouldForwardPrint <- function(message) {
    if (!::PBench.Bootstrap.SuppressModuleOutput) {
        return true;
    }
    if (::PBench.Bootstrap.Verbose) {
        return true;
    }

    local s = "" + message;
    return s.find(::PBench.Bootstrap.EventBegin) != null
        || s.find(::PBench.Bootstrap.EventEnd) != null;
};

::PBench.Bootstrap.WithFilteredPrint <- function(fn) {
    if (!::PBench.Bootstrap.SuppressModuleOutput
        || !("printl" in getroottable())) {
        return fn();
    }

    local root = getroottable();
    local originalPrintl = root.printl;
    try {
        root.printl = function(message):(originalPrintl) {
            if (::PBench.Bootstrap.ShouldForwardPrint(message)) {
                originalPrintl(message);
            }
        };
    }
    catch (e) {
        return fn();
    }

    try {
        local result = fn();
        root.printl = originalPrintl;
        return result;
    }
    catch (e) {
        root.printl = originalPrintl;
        throw e;
    }
};

::PBench.Bootstrap.Include <- function(scriptName) {
    try {
        local loaded = ::PBench.Bootstrap.WithFilteredPrint(function():(scriptName) {
            if ((scriptName == "pbench/third_party/ppmod"
                || scriptName == "pbench/third_party/PCapture")
                && "DoIncludeScript" in getroottable()) {
                DoIncludeScript(scriptName, getroottable());
                return true;
            }

            if ("IncludeScript" in getroottable()) {
                IncludeScript(scriptName);
                return true;
            }

            if ("DoIncludeScript" in getroottable()) {
                DoIncludeScript(scriptName, getroottable());
                return true;
            }

            ::PBench.Bootstrap.Log("error", "IncludeScript is not available.");
            return false;
        });

        if (loaded) {
            ::PBench.Bootstrap.Log("debug", "loaded " + scriptName);
            return true;
        }
    }
    catch (e) {
        ::PBench.Bootstrap.Log("error", "loading " + scriptName + ": " + e);
    }

    return false;
};

::PBench.Bootstrap.LoadAll <- function() {
    local loaded = 0;

    foreach (scriptName in ::PBench.Bootstrap.Scripts) {
        if (::PBench.Bootstrap.Include(scriptName)) {
            loaded += 1;
        }
    }

    ::PBench.Bootstrap.Log("info", "loaded " + loaded + "/"
        + ::PBench.Bootstrap.Scripts.len() + " scripts");
    return loaded == ::PBench.Bootstrap.Scripts.len();
};

::PBench.Bootstrap.EmitReady <- function(
    mapId,
    setupPlayerDeath,
    playerDeathConnections) {
    local extra = "\"setup_player_death\":"
        + (setupPlayerDeath ? "true" : "false");
    extra += ",\"player_death_connections\":" + playerDeathConnections;
    extra += ",\"player_view_ready\":"
        + (::PBench.PlayerView.IsReady() ? "true" : "false");
    extra += ",\"tick_count\":" + ::PBench.Runtime.TickCount;
    extra += ",\"tick_loop_started\":"
        + (::PBench.MapLoader.TickTimer != null ? "true" : "false");
    ::PBench.PrintEvent("pbench_ready", extra);
};

::PBench.Bootstrap.InitBase <- function(mapId, options = null) {
    local setupPlayerDeath = true;
    local playerDeathConnections = 0;
    local timeLimitSeconds = 300.0;
    local initialPlayTimeSeconds = 0.0;

    if (options != null && typeof options == "table") {
        if ("setup_player_death" in options) {
            setupPlayerDeath = options.setup_player_death;
        }
        if ("time_limit_seconds" in options) {
            timeLimitSeconds = options.time_limit_seconds;
        }
        if ("initial_play_time_seconds" in options) {
            initialPlayTimeSeconds = options.initial_play_time_seconds;
        }
    }

    try {
        if (mapId == null || mapId == "") {
            ::PBench.Bootstrap.Log("error", "map_id is required.");
            return false;
        }

        if (!::PBench.Bootstrap.LoadAll()) {
            ::PBench.Bootstrap.Log("error", "not all pbench scripts loaded.");
            return false;
        }
        // Explicit benchmark capability; inspection/manual sessions retain their
        // own lifecycle and are not silently frozen by a new module.
        ::PBench.Completion.Enabled = options != null
            && "terminal_snapshots" in options && options.terminal_snapshots;

        if (setupPlayerDeath) {
            if ("PlayerDeath" in ::PBench
                && "Setup" in ::PBench.PlayerDeath) {
                playerDeathConnections = ::PBench.PlayerDeath.Setup(false);
            }
            else {
                ::PBench.Bootstrap.Log(
                    "error",
                    "player death setup is not available.");
                return false;
            }
        }

        if (!("MapLoader" in ::PBench)) {
            ::PBench.Bootstrap.Log("error", "map_loader is not loaded.");
            return false;
        }

        ::PBench.Bootstrap.CurrentInit = {
            map_id = "" + mapId,
            setup_player_death = setupPlayerDeath,
            player_death_connections = playerDeathConnections,
            time_limit_seconds = timeLimitSeconds,
            initial_play_time_seconds = initialPlayTimeSeconds
        };
    }
    catch (e) {
        ::PBench.Bootstrap.Log("error", "init base failed: " + e);
        return false;
    }

    return true;
};

::PBench.Bootstrap.CompleteRuntimeInit <- function() {
    local init = ::PBench.Bootstrap.CurrentInit;
    try {
        if (init.time_limit_seconds != null
            && "Runtime" in ::PBench
            && "ConfigureTimeLimit" in ::PBench.Runtime) {
            ::PBench.Runtime.ConfigureTimeLimit(
                init.time_limit_seconds,
                init.initial_play_time_seconds,
                true);
        }
        else if ("Runtime" in ::PBench
            && "StartLifeTimer" in ::PBench.Runtime) {
            // Python-owned runs still need life-relative event and effort time,
            // but deliberately do not start the VScript time-limit loop.
            ::PBench.Runtime.StopTimeLimitLoop();
            ::PBench.Runtime.TimeLimitSeconds = 0.0;
            ::PBench.Runtime.StartLifeTimer(init.initial_play_time_seconds);
        }
        if (!::PBench.MapLoader.StartRuntime(
            ::PBench.MapLoader.TickInterval)) {
            ::PBench.Bootstrap.Log("error", "runtime start failed.");
            return false;
        }
    }
    catch (e) {
        ::PBench.Bootstrap.Log("error", "runtime init failed: " + e);
        return false;
    }

    ::PBench.Bootstrap.EmitReady(
        init.map_id,
        init.setup_player_death,
        init.player_death_connections);
    return true;
};

::PBench.Bootstrap.TeleportPlayerPastPreEntranceDoor <- function() {
    local playerEnt = null;
    local doorEnt = null;
    try {
        playerEnt = ::PBench.Player.Get();
        doorEnt = Entities.FindByName(null, "@entrance_airlock_door");
        if (playerEnt == null) {
            ::PBench.Bootstrap.Log("error", "cannot prepare start pose: player not found.");
            return false;
        }
        if (doorEnt == null) {
            ::PBench.Bootstrap.Log(
                "error",
                "cannot prepare start pose: @entrance_airlock_door not found.");
            return false;
        }

        local doorOrigin = doorEnt.GetOrigin();
        local doorForward = doorEnt.GetForwardVector();
        local doorAngles = doorEnt.GetAngles();
        local targetOrigin = doorOrigin - doorForward * 58.0;

        playerEnt.SetAbsOrigin(targetOrigin);
        playerEnt.SetVelocity(Vector(0.0, 0.0, 0.0));
        playerEnt.SetAngles(0.0, doorAngles.y + 180.0, 0.0);
    }
    catch (e) {
        ::PBench.Bootstrap.Log("error", "failed to prepare start pose: " + e);
        return false;
    }
    return true;
};

::PBench.Bootstrap.FinishInit <- function() {
    try {
        if (!("MapLoader" in ::PBench)
            || !("SpecRegistered" in ::PBench.MapLoader)
            || !::PBench.MapLoader.SpecRegistered) {
            ::PBench.Bootstrap.Log("error", "map spec is not registered.");
            return false;
        }
        // Python waits for the elevator before initialization. Preserve the
        // natural spawn pose; crossing the airlock is now part of the run.
        // This may complete synchronously or after Source advances enough
        // frames for logic_measure_movement to update PlayerView.
        return ::PBench.MapLoader.StartRuntimeWhenPlayerViewReady(
            ::PBench.MapLoader.TickInterval);
    }
    catch (e) {
        ::PBench.Bootstrap.Log("error", "finish init failed: " + e);
        return false;
    }
};

::PBench.Bootstrap.Init <- function(spec, options = null) {
    if (spec == null || typeof spec != "table") {
        ::PBench.Bootstrap.Log("error", "map spec table is required.");
        return false;
    }
    if (!("map_id" in spec) || spec.map_id == null || spec.map_id == "") {
        ::PBench.Bootstrap.Log("error", "spec.map_id is required.");
        return false;
    }

    local mapId = "" + spec.map_id;
    if (!::PBench.Bootstrap.InitBase(mapId, options)) {
        return false;
    }
    if (!::PBench.MapLoader.RegisterSpec(spec)) {
        ::PBench.Bootstrap.Log(
            "error",
            "map spec registration failed: " + mapId);
        return false;
    }
    return ::PBench.Bootstrap.FinishInit();
};
