printl("********** PBench Player View **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}
if (!("PlayerView" in ::PBench)) {
    ::PBench.PlayerView <- {};
}
if (!("State" in ::PBench.PlayerView)) {
    ::PBench.PlayerView.State <- null;
}
if (!("ViewReadyEventTimer" in ::PBench.PlayerView)) {
    ::PBench.PlayerView.ViewReadyEventTimer <- null;
}
if (!("ViewReadyEventStartedAt" in ::PBench.PlayerView)) {
    ::PBench.PlayerView.ViewReadyEventStartedAt <- -1.0;
}
if (!("ViewReadyEventTimeout" in ::PBench.PlayerView)) {
    ::PBench.PlayerView.ViewReadyEventTimeout <- 5.0;
}

::PBench.PlayerView.IsSameEntity <- function(first, second) {
    if (first == null || second == null) {
        return false;
    }
    local index = ::PBench.Entity.GetIndex(first);
    return index >= 0 && index == ::PBench.Entity.GetIndex(second);
};

// Invocation-local snapshot: validate handles and read angles once. Never cache
// it across ticks, player changes, or map reloads. Ensure may reuse a tracker
// whose initial 370-degree roll sentinel has not yet been overwritten.
::PBench.PlayerView.GetSnapshot <- function(playerEnt = null, requireReady = true) {
    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    local state = ::PBench.PlayerView.State;
    if (playerEnt == null || state == null
        || !("player" in state) || !("controller" in state) || !("eyes" in state)
        || !::PBench.PlayerView.IsSameEntity(state.player, playerEnt)
        || state.controller == null || state.eyes == null) {
        return null;
    }
    try {
        local controllerName = state.controller.GetName();
        local angles = state.eyes.GetAngles();
        local ready = angles != null && angles.z != 370.0;
        if (requireReady && !ready) {
            return null;
        }
        return { eyes = state.eyes, angles = angles, ready = ready,
            controller_name = controllerName };
    }
    catch (e) {
        return null;
    }
};

::PBench.PlayerView.IsValid <- function(playerEnt = null) {
    return ::PBench.PlayerView.GetSnapshot(playerEnt, false) != null;
};

::PBench.PlayerView.Reset <- function() {
    local state = ::PBench.PlayerView.State;
    ::PBench.PlayerView.State = null;
    if (state == null) {
        return false;
    }

    foreach (field in ["controller", "eyes", "eyePoint"]) {
        if (!(field in state) || state[field] == null) {
            continue;
        }
        try {
            EntFireByHandle(state[field], "Kill", "", 0.0, null, null);
        }
        catch (e) {
        }
    }
    return true;
};

::PBench.PlayerView.SetMeasureTarget <- function(controller, playerEnt) {
    if (controller == null || playerEnt == null) {
        return false;
    }
    if ("ppmod" in getroottable() && "scrq_add" in ppmod) {
        local oldName = ::PBench.Entity.GetName(playerEnt);
        local tempName = "pbench_player_view_target_" + Time() + UniqueString();
        EntFireByHandle(playerEnt, "AddOutput", "Targetname " + tempName, 0.0, null, null);
        EntFireByHandle(controller, "SetMeasureTarget", tempName, 0.0, null, null);
        local restoreIdx = ppmod.scrq_add(function(self):(oldName) {
            self.__KeyValueFromString("targetname", oldName);
            self.__KeyValueFromString("Targetname", oldName);
        }, 1);
        EntFireByHandle(
            playerEnt,
            "RunScriptCode",
            "ppmod.scrq_get(" + restoreIdx + ")(self)",
            0.0,
            null,
            null);
        return true;
    }

    local playerName = ::PBench.Entity.GetName(playerEnt);
    if (playerName == "") {
        return false;
    }
    EntFireByHandle(controller, "SetMeasureTarget", playerName, 0.0, null, null);
    return true;
};

::PBench.PlayerView.Ensure <- function(playerEnt = null) {
    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    if (playerEnt == null) {
        return null;
    }
    if (::PBench.PlayerView.IsValid(playerEnt)) {
        return ::PBench.PlayerView.State;
    }
    ::PBench.PlayerView.Reset();

    local controller = null;
    local eyes = null;
    try {
        controller = Entities.CreateByClassname("logic_measure_movement");
        eyes = Entities.CreateByClassname("info_target");
    }
    catch (e) {
        controller = null;
        eyes = null;
    }
    if (controller == null || eyes == null) {
        if (controller != null) {
            EntFireByHandle(controller, "Kill", "", 0.0, null, null);
        }
        return null;
    }

    local controlName = "pbench_player_view_control_" + Time() + UniqueString();
    local eyePointName = "pbench_player_view_point_" + Time() + UniqueString();

    try {
        controller.__KeyValueFromInt("MeasureType", 1);
        controller.__KeyValueFromString("targetname", controlName);
        controller.__KeyValueFromString("Targetname", controlName);
        controller.__KeyValueFromString("TargetReference", controlName);
        controller.__KeyValueFromString("targetreference", controlName);
        eyes.__KeyValueFromString("targetname", eyePointName);
        eyes.__KeyValueFromString("Targetname", eyePointName);

        // This is PCapture's eye-control topology. The output target is a
        // separate info_target, which is also the entity read by GetBasis.
        if (!::PBench.PlayerView.SetMeasureTarget(controller, playerEnt)) {
            EntFireByHandle(controller, "Kill", "", 0.0, null, null);
            EntFireByHandle(eyes, "Kill", "", 0.0, null, null);
            return null;
        }
        EntFireByHandle(controller, "SetMeasureReference", controlName, 0.0, null, null);
        EntFireByHandle(controller, "SetTargetReference", controlName, 0.0, null, null);
        EntFireByHandle(controller, "SetTarget", eyePointName, 0.0, null, null);
        EntFireByHandle(controller, "Enable", "", 0.0, null, null);
        // The controller drives this target. Read eye angles and basis from
        // the target, not from logic_measure_movement itself.
        eyes.SetAngles(0.0, 0.0, 370.0);
    }
    catch (e2) {
        EntFireByHandle(controller, "Kill", "", 0.0, null, null);
        EntFireByHandle(eyes, "Kill", "", 0.0, null, null);
        return null;
    }

    ::PBench.PlayerView.State = {
        player = playerEnt,
        controller = controller,
        eyes = eyes,
        createdAt = Time()
    };
    return ::PBench.PlayerView.State;
};

::PBench.PlayerView.IsReady <- function(playerEnt = null) {
    return ::PBench.PlayerView.GetSnapshot(playerEnt) != null;
};

::PBench.PlayerView.GetEyes <- function(playerEnt = null) {
    local snapshot = ::PBench.PlayerView.GetSnapshot(playerEnt);
    return snapshot == null ? null : snapshot.eyes;
};

::PBench.PlayerView.GetEyePosition <- function(playerEnt = null) {
    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    if (playerEnt == null) {
        return null;
    }
    try {
        return playerEnt.EyePosition();
    }
    catch (e) {
        return null;
    }
};

::PBench.PlayerView.BasisFromEyes <- function(eyes) {
    if (eyes == null) {
        return null;
    }
    return {
        forward = eyes.GetForwardVector(),
        right = eyes.GetLeftVector(),
        up = eyes.GetUpVector()
    };
};

::PBench.PlayerView.GetBasis <- function(playerEnt = null) {
    return ::PBench.PlayerView.BasisFromEyes(::PBench.PlayerView.GetEyes(playerEnt));
};

::PBench.PlayerView.StopViewReadyEventLoop <- function() {
    if (::PBench.PlayerView.ViewReadyEventTimer == null) {
        return false;
    }
    try {
        ::PBench.PlayerView.ViewReadyEventTimer.Destroy();
    }
    catch (e) {
    }
    ::PBench.PlayerView.ViewReadyEventTimer = null;
    ::PBench.PlayerView.ViewReadyEventStartedAt = -1.0;
    ::PBench.PlayerView.ViewReadyEventTimeout = 5.0;
    return true;
};

::PBench.PlayerView.EmitReadyEvent <- function(eventType) {
    local extra = "\"status\":" + ::PBench.PlayerView.StatusJson();
    ::PBench.PrintEvent(eventType, extra);
};

::PBench.PlayerView.StartViewReadyEventLoop <- function(
    timeout = 5.0,
    interval = 0.1) {
    ::PBench.PlayerView.StopViewReadyEventLoop();

    local playerEnt = ::PBench.Player.Get();
    if (playerEnt == null) {
        ::PBench.PlayerView.EmitReadyEvent("player_view_timeout");
        return false;
    }

    if (::PBench.PlayerView.Ensure(playerEnt) == null) {
        ::PBench.PlayerView.EmitReadyEvent("player_view_timeout");
        return false;
    }

    if (::PBench.PlayerView.IsReady(playerEnt)) {
        ::PBench.PlayerView.EmitReadyEvent("player_view_ready");
        return true;
    }

    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        ::PBench.PlayerView.EmitReadyEvent("player_view_timeout");
        return false;
    }

    ::PBench.PlayerView.ViewReadyEventStartedAt = Time();
    ::PBench.PlayerView.ViewReadyEventTimeout = timeout;
    ::PBench.PlayerView.ViewReadyEventTimer = ppmod.interval(function() {
        ::PBench.PlayerView.ViewReadyEventTick();
    }, interval, "pbench_player_view_ready_event");
    return true;
};

::PBench.PlayerView.ViewReadyEventTick <- function() {
    local playerEnt = ::PBench.Player.Get();
    if (playerEnt != null && ::PBench.PlayerView.IsReady(playerEnt)) {
        ::PBench.PlayerView.StopViewReadyEventLoop();
        ::PBench.PlayerView.EmitReadyEvent("player_view_ready");
        return;
    }

    if (::PBench.PlayerView.ViewReadyEventStartedAt >= 0.0
        && Time() - ::PBench.PlayerView.ViewReadyEventStartedAt
            > ::PBench.PlayerView.ViewReadyEventTimeout) {
        ::PBench.PlayerView.StopViewReadyEventLoop();
        ::PBench.PlayerView.EmitReadyEvent("player_view_timeout");
    }
};

::PBench.PlayerView.StatusJson <- function() {
    local playerEnt = ::PBench.Player.Get();
    local state = ::PBench.PlayerView.State;
    local controller = null;
    local eyes = null;
    if (state != null) {
        if ("controller" in state) {
            controller = state.controller;
        }
        if ("eyes" in state) {
            eyes = state.eyes;
        }
    }
    local snapshot = ::PBench.PlayerView.GetSnapshot(playerEnt, false);
    local angles = snapshot == null ? null : snapshot.angles;
    // Diagnostics still report a surviving eyes handle when another part of
    // the tracker is invalid. Healthy status queries reuse the snapshot.
    if (snapshot == null && eyes != null) {
        try { angles = eyes.GetAngles(); }
        catch (e) { eyes = null; }
    }

    local json = "{\"player_found\":" + (playerEnt != null ? "true" : "false");
    json += ",\"state_present\":" + (state != null ? "true" : "false");
    json += ",\"eyes_valid\":" + (eyes != null ? "true" : "false");
    json += ",\"ready\":" + (snapshot != null && snapshot.ready ? "true" : "false");
    json += ",\"player_name\":" + ::PBench.Json.String(::PBench.Entity.GetName(playerEnt));
    json += ",\"controller_name\":" + ::PBench.Json.String(snapshot == null
        ? ::PBench.Entity.GetName(controller) : snapshot.controller_name);
    json += ",\"eyes_name\":" + ::PBench.Json.String(::PBench.Entity.GetName(eyes));
    json += ",\"angles\":" + ::PBench.Json.Vector(angles);
    json += "}";
    return json;
};

::PBench.PlayerViewLoaded <- true;

printl("********** PBench Player View **********");
