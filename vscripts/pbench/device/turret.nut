printl("********** PBench Turret **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Turret" in ::PBench)) {
    ::PBench.Turret <- {};
}
else {
    ::PBench.Turret = {};
}

::PBench.Turret.Predicate <- {};
::PBench.Turret.Output <- {};

::PBench.Turret.Classname <- "npc_portal_turret_floor";

::PBench.Device.AttachState(::PBench.Turret, "Turret", {
    Alive = {}
});

::PBench.Turret.EntityDefaults <- {
    held = false,
    painted = false,
    damaged = false,
    deployed = false,
    tipped = false,
    destroyed = false
};
::PBench.Turret.EntityStates <- {};

::PBench.Turret.EnsureEntityState <- function(targetname, classname = "npc_portal_turret_floor", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Turret, targetname, classname, category);
};

::PBench.Turret.SetEntityValue <- function(targetname, key, value, classname = "npc_portal_turret_floor") {
    return ::PBench.Device.SetEntityValue(::PBench.Turret, targetname, key, value, classname);
};

::PBench.Turret.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Turret, ent, key, value, "npc_portal_turret_floor");
};

::PBench.Turret.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Turret.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Turret.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Turret.GetEntityIndex <- function(ent) {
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

::PBench.Turret.GetEntityClassname <- function(ent) {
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

::PBench.Turret.GetEntityName <- function(ent) {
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

::PBench.Turret.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Turret.Str(
        ::PBench.Turret.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Turret.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Turret.IsTurretEntity <- function(ent) {
    return ::PBench.Turret.GetEntityClassname(ent)
        == ::PBench.Turret.Classname;
};

::PBench.Turret.Output.MarkAlive <- function(turret) {
    local name = ::PBench.Turret.GetEntityName(turret);
    if (name == "") {
        return false;
    }
    if (name in ::PBench.Turret.State.Alive
        && !::PBench.Turret.State.Alive[name]) {
        return false;
    }
    ::PBench.Turret.State.Alive.rawset(name, true);
    return true;
};

::PBench.Turret.Output.MarkDead <- function(targetname) {
    if (targetname == null || targetname == "") {
        return true;
    }
    if (targetname in ::PBench.Turret.State.Alive
        && !::PBench.Turret.State.Alive[targetname]) {
        return false;
    }
    ::PBench.Turret.State.Alive.rawset(targetname, false);
    return true;
};

::PBench.Turret.Output.FindByName <- function(targetname) {
    if (targetname == null || targetname == "") {
        return null;
    }
    try {
        return Entities.FindByName(null, targetname);
    }
    catch (e) {
        return null;
    }
};

::PBench.Turret.Output.PrintDeathEvent <- function(targetname, synthetic) {
    local extra = "\"device\":" + ::PBench.Turret.Str("turret");
    extra += ",\"trigger_entity\":" + ::PBench.Turret.Str(targetname);
    extra += ",\"trigger_function\":" + ::PBench.Turret.Str("OnDeath");
    extra += ",\"synthetic\":" + (synthetic ? "true" : "false");
    ::PBench.PrintEvent("event", extra);
    return true;
};


::PBench.Turret.Output.OnPhysGunPickup <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "held", true);
    ::PBench.Device.PrintOutputEvent("turret", "OnPhysGunPickup", turret);
};

::PBench.Turret.Output.OnPhysGunDrop <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "held", false);
    ::PBench.Device.PrintOutputEvent("turret", "OnPhysGunDrop", turret);
};

::PBench.Turret.Output.OnPainted <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "painted", true);
};

::PBench.Turret.Output.OnDamaged <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "damaged", true);
};

::PBench.Turret.Output.OnDeploy <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "deployed", true);
    ::PBench.Turret.SetEntityValueByEnt(turret, "tipped", false);
};

::PBench.Turret.Output.OnRetire <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "deployed", false);
};

::PBench.Turret.Output.OnTipped <- function() {
    local turret = ::PBench.Turret.GetCaller();
    ::PBench.Turret.SetEntityValueByEnt(turret, "tipped", true);
    ::PBench.Turret.SetEntityValueByEnt(turret, "deployed", false);
};

::PBench.Turret.Output.OnDeath <- function() {
    local turret = ::PBench.Turret.GetCaller();
    local targetname = ::PBench.Turret.GetEntityName(turret);
    ::PBench.Turret.SetEntityValueByEnt(turret, "destroyed", true);
    ::PBench.Turret.SetEntityValueByEnt(turret, "held", false);
    ::PBench.Turret.SetEntityValueByEnt(turret, "deployed", false);
    if (::PBench.Turret.Output.MarkDead(targetname)) {
        ::PBench.Turret.Output.PrintDeathEvent(targetname, false);
    }
};

::PBench.Turret.Output.MarkTracked <- function(turret) {
    try {
        turret.ValidateScriptScope();
        local scope = turret.GetScriptScope();
        if ("PBenchTurretTracked" in scope) {
            return false;
        }
        scope.PBenchTurretTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.Turret.Output.ConnectTurret <- function(turret) {
    ::ppmod.addscript(turret, "OnPhysGunPickup", function() {
        ::PBench.Turret.Output.OnPhysGunPickup();
    });
    ::ppmod.addscript(turret, "OnPhysGunDrop", function() {
        ::PBench.Turret.Output.OnPhysGunDrop();
    });
    ::ppmod.addscript(turret, "OnPainted", function() {
        ::PBench.Turret.Output.OnPainted();
    });
    ::ppmod.addscript(turret, "OnDamaged", function() {
        ::PBench.Turret.Output.OnDamaged();
    });
    ::ppmod.addscript(turret, "OnDeploy", function() {
        ::PBench.Turret.Output.OnDeploy();
    });
    ::ppmod.addscript(turret, "OnRetire", function() {
        ::PBench.Turret.Output.OnRetire();
    });
    ::ppmod.addscript(turret, "OnTipped", function() {
        ::PBench.Turret.Output.OnTipped();
    });
    ::ppmod.addscript(turret, "OnDeath", function() {
        ::PBench.Turret.Output.OnDeath();
    });
};

::PBench.Turret.Output.RefreshTracking <- function(verbose = true) {
    local count = 0;
    local turret = null;

    while ((turret = Entities.FindByClassname(
        turret,
        ::PBench.Turret.Classname)) != null) {
        ::PBench.Turret.Output.MarkAlive(turret);

        if (!::PBench.Turret.Output.MarkTracked(turret)) {
            continue;
        }

        try {
            ::PBench.Turret.Output.ConnectTurret(turret);
            count += 1;
        }
        catch (e) {
            printl("PBench turret trigger warning: failed to connect outputs: " + e);
        }
    }

    if (verbose) {
        printl("PBench turret trigger connected: " + count
            + " new turrets");
    }
    return count;
};

::PBench.Turret.Output.TickDeathDiff <- function() {
    local missing = [];
    foreach (targetname, alive in ::PBench.Turret.State.Alive) {
        if (!alive) {
            continue;
        }
        if (::PBench.Turret.Output.FindByName(targetname) != null) {
            continue;
        }
        missing.append(targetname);
    }

    foreach (targetname in missing) {
        if (::PBench.Turret.Output.MarkDead(targetname)) {
            ::PBench.Turret.Output.PrintDeathEvent(targetname, true);
        }
    }
    return missing.len();
};

::PBench.Turret.Output.Tick <- function() {
    return ::PBench.Turret.Output.TickDeathDiff();
};

::PBench.Turret.Output.Setup <- function() {
    return ::PBench.Turret.Output.RefreshTracking(true);
};

::PBench.Turret.Predicate.GetHeldEntity <- function(agent = null) {
    foreach (targetname, state in ::PBench.Turret.EntityStates) {
        if ("held" in state && state.held) {
            return ::PBench.Turret.Predicate.FindByName(targetname);
        }
    }
    return null;
};

::PBench.Turret.Predicate.IsHoldingTurret <- function(agent = null) {
    local heldEnt = ::PBench.Turret.Predicate.GetHeldEntity(agent);
    return ::PBench.Turret.IsTurretEntity(heldEnt);
};

::PBench.Turret.Predicate.FindByName <- function(targetname) {
    if (targetname == null || targetname == "") {
        return null;
    }
    try {
        return Entities.FindByName(null, targetname);
    }
    catch (e) {
        return null;
    }
};

::PBench.Turret.Predicate.IsHeld <- function(turret = null) {
    if (turret == null) {
        local heldEnt = ::PBench.Turret.Predicate.GetHeldEntity(null);
        return ::PBench.Turret.IsTurretEntity(heldEnt);
    }
    if (typeof turret == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Turret, turret, "held", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Turret, turret, "held", false);
};

::PBench.Turret.Predicate.IsPainted <- function(turret) {
    if (typeof turret == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Turret, turret, "painted", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Turret, turret, "painted", false);
};

::PBench.Turret.Predicate.IsDeployed <- function(turret) {
    if (typeof turret == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Turret, turret, "deployed", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Turret, turret, "deployed", false);
};

::PBench.Turret.Predicate.IsTipped <- function(turret) {
    if (typeof turret == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Turret, turret, "tipped", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Turret, turret, "tipped", false);
};

::PBench.Turret.Predicate.IsDamaged <- function(turret) {
    if (typeof turret == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Turret, turret, "damaged", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Turret, turret, "damaged", false);
};

::PBench.Turret.Predicate.IsDestroyed <- function(turret) {
    local targetname = "";
    if (typeof turret == "string") {
        targetname = turret;
    }
    else {
        targetname = ::PBench.Turret.GetEntityName(turret);
    }
    return targetname in ::PBench.Turret.State.Alive
        && !::PBench.Turret.State.Alive[targetname];
};

::PBench.Turret.Predicate.PrintBoolPredicate <- function(printId, result, turret) {
    local extra = "\"result\":" + ::PBench.Turret.BoolJson(result);
    extra += ",\"turret_entity\":" + ::PBench.Turret.EntityToJson(turret);
    extra += ",\"predicate_name\":" + ::PBench.Turret.Str(printId);
    extra += ",\"predicate_entity\":"
        + ::PBench.Turret.Str(::PBench.Turret.GetEntityName(turret));
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Turret.Predicate.PrintIsHoldingTurret <- function(agent = null) {
    local heldEnt = ::PBench.Turret.Predicate.GetHeldEntity(agent);
    local extra = "\"result\":" + ::PBench.Turret.BoolJson(
        ::PBench.Turret.Predicate.IsHoldingTurret(agent));
    extra += ",\"held_entity\":" + ::PBench.Turret.EntityToJson(heldEnt);
    extra += ",\"predicate_name\":"
        + ::PBench.Turret.Str("PrintIsHoldingTurret");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Turret.Predicate.PrintIsHeld <- function(turret = null) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsHeld",
        ::PBench.Turret.Predicate.IsHeld(turret),
        turret);
};

::PBench.Turret.Predicate.PrintIsPainted <- function(turret) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsPainted",
        ::PBench.Turret.Predicate.IsPainted(turret),
        turret);
};

::PBench.Turret.Predicate.PrintIsDeployed <- function(turret) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsDeployed",
        ::PBench.Turret.Predicate.IsDeployed(turret),
        turret);
};

::PBench.Turret.Predicate.PrintIsTipped <- function(turret) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsTipped",
        ::PBench.Turret.Predicate.IsTipped(turret),
        turret);
};

::PBench.Turret.Predicate.PrintIsDamaged <- function(turret) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsDamaged",
        ::PBench.Turret.Predicate.IsDamaged(turret),
        turret);
};

::PBench.Turret.Predicate.PrintIsDestroyed <- function(turret) {
    ::PBench.Turret.Predicate.PrintBoolPredicate(
        "PrintIsDestroyed",
        ::PBench.Turret.Predicate.IsDestroyed(turret),
        turret);
};

::PBench.Turret.PrintTurrets <- function() {
    local count = 0;
    local turret = null;

    while ((turret = Entities.FindByClassname(
        turret,
        ::PBench.Turret.Classname)) != null) {
        printl("PBench turret: present name="
            + ::PBench.Turret.GetEntityName(turret)
            + " entity_index=" + ::PBench.Turret.GetEntityIndex(turret)
            + " classname=" + ::PBench.Turret.GetEntityClassname(turret));
        count += 1;
    }

    printl("PBench turret: count = " + count);
};

::PBench.Turret.Help <- function() {
    printl("PBench turret device loaded.");
    printl("Try:");
    printl("script PBench.Turret.Output.RefreshTracking()");
    printl("script PBench.Turret.Predicate.PrintIsHoldingTurret()");
    printl("script PBench.Turret.PrintTurrets()");
};

::PBench.Turret.Output.Setup();
::PBench.Turret.Help();

printl("********** PBench Turret **********");
