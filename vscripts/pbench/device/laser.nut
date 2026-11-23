printl("********** PBench Laser **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Laser" in ::PBench)) {
    ::PBench.Laser <- {};
}
else {
    ::PBench.Laser = {};
}

::PBench.Laser.Predicate <- {};
::PBench.Laser.Output <- {};


::PBench.Laser.ClassKinds <- {
    prop_laser_catcher = "catcher",
    prop_laser_relay = "relay"
};

::PBench.Device.AttachState(::PBench.Laser, "Laser", {});

::PBench.Laser.EntityDefaults <- {
    powered = false
};
::PBench.Laser.EntityStates <- {};

::PBench.Laser.EnsureEntityState <- function(targetname, classname = "prop_laser_catcher", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Laser, targetname, classname, category);
};

::PBench.Laser.SetEntityValue <- function(targetname, key, value, classname = "prop_laser_catcher") {
    return ::PBench.Device.SetEntityValue(::PBench.Laser, targetname, key, value, classname);
};

::PBench.Laser.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Laser, ent, key, value);
};

::PBench.Laser.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Laser.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Laser.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Laser.GetEntityIndex <- function(ent) {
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

::PBench.Laser.GetEntityClassname <- function(ent) {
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

::PBench.Laser.GetEntityOrigin <- function(ent) {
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

::PBench.Laser.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Laser.Str(
        ::PBench.Laser.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Laser.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Laser.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Laser.GetKind <- function(laser) {
    local classname = ::PBench.Laser.GetEntityClassname(laser);
    if (classname in ::PBench.Laser.ClassKinds) {
        return ::PBench.Laser.ClassKinds[classname];
    }
    return "unknown";
};

::PBench.Laser.IsLaserEntity <- function(ent) {
    return ::PBench.Laser.GetEntityClassname(ent) in ::PBench.Laser.ClassKinds;
};


::PBench.Laser.Output.OnPowered <- function() {
    local laser = ::PBench.Laser.GetCaller();
    ::PBench.Laser.SetEntityValueByEnt(laser, "powered", true);
    ::PBench.Device.PrintOutputEvent("laser", "OnPowered", laser);
};

::PBench.Laser.Output.OnUnpowered <- function() {
    local laser = ::PBench.Laser.GetCaller();
    ::PBench.Laser.SetEntityValueByEnt(laser, "powered", false);
    ::PBench.Device.PrintOutputEvent("laser", "OnUnpowered", laser);
};

::PBench.Laser.Output.MarkTracked <- function(laser) {
    try {
        laser.ValidateScriptScope();
        local scope = laser.GetScriptScope();
        if ("PBenchLaserTracked" in scope) {
            return false;
        }
        scope.PBenchLaserTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.Laser.Output.ConnectLaser <- function(laser) {
    ::ppmod.addscript(laser, "OnPowered", function() {
        ::PBench.Laser.Output.OnPowered();
    });
    ::ppmod.addscript(laser, "OnUnpowered", function() {
        ::PBench.Laser.Output.OnUnpowered();
    });
};

::PBench.Laser.Output.Setup <- function(verbose = true) {
    local count = 0;

    foreach (classname, kind in ::PBench.Laser.ClassKinds) {
        local laser = null;
        while ((laser = Entities.FindByClassname(laser, classname)) != null) {
            if (!::PBench.Laser.Output.MarkTracked(laser)) {
                continue;
            }

            try {
                ::PBench.Laser.Output.ConnectLaser(laser);
                count += 1;
            }
            catch (e) {
                printl("PBench laser trigger warning: failed to connect outputs: " + e);
            }
        }
    }

    if (verbose) {
        printl("PBench laser trigger connected: " + count
            + " new lasers");
    }
    return count;
};

::PBench.Laser.Predicate.IsPowered <- function(laser) {
    if (typeof laser == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Laser, laser, "powered", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Laser, laser, "powered", false);
};

::PBench.Laser.Predicate.IsAnyPowered <- function() {
    foreach (targetname, state in ::PBench.Laser.EntityStates) {
        if ("powered" in state && state.powered) {
            return true;
        }
    }
    return false;
};

::PBench.Laser.Predicate.IsKind <- function(laser, kind) {
    return ::PBench.Laser.GetKind(laser) == kind;
};

::PBench.Laser.Predicate.IsCatcher <- function(laser) {
    return ::PBench.Laser.Predicate.IsKind(laser, "catcher");
};

::PBench.Laser.Predicate.IsRelay <- function(laser) {
    return ::PBench.Laser.Predicate.IsKind(laser, "relay");
};

::PBench.Laser.Predicate.PrintBoolPredicate <- function(printId, result, laser) {
    local extra = "\"result\":" + ::PBench.Laser.BoolJson(result);
    extra += ",\"laser_kind\":" + ::PBench.Laser.Str(::PBench.Laser.GetKind(laser));
    extra += ",\"laser_entity\":" + ::PBench.Laser.EntityToJson(laser);
    extra += ",\"predicate_name\":" + ::PBench.Laser.Str(printId);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Laser.Predicate.PrintIsPowered <- function(laser) {
    ::PBench.Laser.Predicate.PrintBoolPredicate(
        "PrintIsPowered",
        ::PBench.Laser.Predicate.IsPowered(laser),
        laser);
};

::PBench.Laser.Predicate.PrintIsAnyPowered <- function() {
    local extra = "\"result\":" + ::PBench.Laser.BoolJson(
        ::PBench.Laser.Predicate.IsAnyPowered());
    extra += ",\"predicate_name\":"
        + ::PBench.Laser.Str("PrintIsAnyPowered");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Laser.PrintLasers <- function() {
    local count = 0;

    foreach (classname, kind in ::PBench.Laser.ClassKinds) {
        local laser = null;
        while ((laser = Entities.FindByClassname(laser, classname)) != null) {
            printl("PBench laser: present kind=" + ::PBench.Laser.GetKind(laser)
                + " entity_index=" + ::PBench.Laser.GetEntityIndex(laser)
                + " classname=" + ::PBench.Laser.GetEntityClassname(laser)
                + " origin="
                + ::PBench.Laser.VectorStr(::PBench.Laser.GetEntityOrigin(laser)));
            count += 1;
        }
    }

    printl("PBench laser: count = " + count);
};

::PBench.Laser.Help <- function() {
    printl("PBench laser device loaded.");
    printl("Try:");
    printl("script PBench.Laser.Predicate.PrintIsAnyPowered()");
    printl("script PBench.Laser.PrintLasers()");
};

::PBench.Laser.Output.Setup();
::PBench.Laser.Help();

printl("********** PBench Laser **********");
