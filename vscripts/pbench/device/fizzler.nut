printl("********** PBench Fizzler **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Fizzler" in ::PBench)) {
    ::PBench.Fizzler <- {};
}
else {
    ::PBench.Fizzler = {};
}

::PBench.Fizzler.Predicate <- {};
::PBench.Fizzler.Output <- {};

::PBench.Fizzler.Classname <- "trigger_portal_cleanser";

::PBench.Device.AttachState(::PBench.Fizzler, "Fizzler", {
    Touching = {}
});

::PBench.Fizzler.EntityDefaults <- {
    dissolved = false,
    fizzled = false,
    touching = false
};
::PBench.Fizzler.EntityStates <- {};

::PBench.Fizzler.EnsureEntityState <- function(targetname, classname = "trigger_portal_cleanser", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Fizzler, targetname, classname, category);
};

::PBench.Fizzler.SetEntityValue <- function(targetname, key, value, classname = "trigger_portal_cleanser") {
    return ::PBench.Device.SetEntityValue(::PBench.Fizzler, targetname, key, value, classname);
};

::PBench.Fizzler.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Fizzler, ent, key, value, "trigger_portal_cleanser");
};

::PBench.Fizzler.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Fizzler.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Fizzler.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Fizzler.GetActivator <- function() {
    if ("activator" in getroottable()) {
        return activator;
    }
    return null;
};

::PBench.Fizzler.GetEntityIndex <- function(ent) {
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

::PBench.Fizzler.GetEntityClassname <- function(ent) {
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

::PBench.Fizzler.GetEntityOrigin <- function(ent) {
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

::PBench.Fizzler.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Fizzler.Str(
        ::PBench.Fizzler.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Fizzler.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Fizzler.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Fizzler.IsFizzlerEntity <- function(ent) {
    return ::PBench.Fizzler.GetEntityClassname(ent)
        == ::PBench.Fizzler.Classname;
};

::PBench.Fizzler.RememberTouchEvent <- function(fizzler, activatorEnt, eventName) {
    local fizzlerIdx = ::PBench.Fizzler.GetEntityIndex(fizzler);
    local activatorIdx = ::PBench.Fizzler.GetEntityIndex(activatorEnt);
    if (fizzlerIdx >= 0 && activatorIdx >= 0) {
        local key = "" + fizzlerIdx + ":" + activatorIdx;
        if (eventName == "start_touch") {
            ::PBench.Fizzler.State.Touching.rawset(key, true);
        }
        else if (key in ::PBench.Fizzler.State.Touching) {
            ::PBench.Fizzler.State.Touching.rawdelete(key);
        }
    }
    return fizzlerIdx;
};


::PBench.Fizzler.Output.OnDissolve <- function() {
    local fizzler = ::PBench.Fizzler.GetCaller();
    ::PBench.Fizzler.SetEntityValueByEnt(fizzler, "dissolved", true);
    ::PBench.Device.PrintOutputEvent("fizzler", "OnDissolve", fizzler);
};

::PBench.Fizzler.Output.OnFizzle <- function() {
    local fizzler = ::PBench.Fizzler.GetCaller();
    ::PBench.Fizzler.SetEntityValueByEnt(fizzler, "fizzled", true);
    // The cleanser removes every placed portal when it fires. The event is
    // named for that whole-chamber effect. Portal owns per-color invalidation;
    // DeactivateAll is idempotent with Portal's standalone native output hook.
    ::PBench.Device.PrintOutputEvent("fizzler", "OnFizzleAllPortals", fizzler);
    if ("Portal" in ::PBench && "DeactivateAll" in ::PBench.Portal) {
        ::PBench.Portal.DeactivateAll();
    }
};

::PBench.Fizzler.Output.OnStartTouch <- function() {
    local fizzler = ::PBench.Fizzler.GetCaller();
    local activatorEnt = ::PBench.Fizzler.GetActivator();
    ::PBench.Fizzler.RememberTouchEvent(fizzler, activatorEnt, "start_touch");
    ::PBench.Fizzler.SetEntityValueByEnt(fizzler, "touching", true);
};

::PBench.Fizzler.Output.OnEndTouch <- function() {
    local fizzler = ::PBench.Fizzler.GetCaller();
    local activatorEnt = ::PBench.Fizzler.GetActivator();
    ::PBench.Fizzler.RememberTouchEvent(fizzler, activatorEnt, "end_touch");
    ::PBench.Fizzler.SetEntityValueByEnt(fizzler, "touching", false);
};

::PBench.Fizzler.Output.MarkTracked <- function(fizzler) {
    try {
        fizzler.ValidateScriptScope();
        local scope = fizzler.GetScriptScope();
        if ("PBenchFizzlerTracked" in scope) {
            return false;
        }
        scope.PBenchFizzlerTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.Fizzler.Output.ConnectFizzler <- function(fizzler) {
    ::ppmod.addscript(fizzler, "OnDissolve", function() {
        ::PBench.Fizzler.Output.OnDissolve();
    });
    ::ppmod.addscript(fizzler, "OnFizzle", function() {
        ::PBench.Fizzler.Output.OnFizzle();
    });
    ::ppmod.addscript(fizzler, "OnStartTouch", function() {
        ::PBench.Fizzler.Output.OnStartTouch();
    });
    ::ppmod.addscript(fizzler, "OnEndTouch", function() {
        ::PBench.Fizzler.Output.OnEndTouch();
    });
};

::PBench.Fizzler.Output.Setup <- function(verbose = true) {
    local count = 0;
    local fizzler = null;

    while ((fizzler = Entities.FindByClassname(
        fizzler,
        ::PBench.Fizzler.Classname)) != null) {
        if (!::PBench.Fizzler.Output.MarkTracked(fizzler)) {
            continue;
        }

        try {
            ::PBench.Fizzler.Output.ConnectFizzler(fizzler);
            count += 1;
        }
        catch (e) {
            printl("PBench fizzler trigger warning: failed to connect outputs: " + e);
        }
    }

    if (verbose) {
        printl("PBench fizzler trigger connected: " + count
            + " new fizzlers");
    }
    return count;
};

::PBench.Fizzler.Predicate.HasDissolved <- function(fizzler) {
    if (typeof fizzler == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Fizzler, fizzler, "dissolved", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Fizzler, fizzler, "dissolved", false);
};

::PBench.Fizzler.Predicate.HasFizzled <- function(fizzler) {
    if (typeof fizzler == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Fizzler, fizzler, "fizzled", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Fizzler, fizzler, "fizzled", false);
};

::PBench.Fizzler.Predicate.PrintBoolPredicate <- function(
    predicateName,
    result,
    fizzler) {
    local extra = "\"result\":" + ::PBench.Fizzler.BoolJson(result);
    extra += ",\"fizzler_entity\":"
        + ::PBench.Fizzler.EntityToJson(fizzler);
    extra += ",\"predicate_name\":" + ::PBench.Fizzler.Str(predicateName);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Fizzler.Predicate.PrintHasDissolved <- function(fizzler) {
    ::PBench.Fizzler.Predicate.PrintBoolPredicate(
        "PrintHasDissolved",
        ::PBench.Fizzler.Predicate.HasDissolved(fizzler),
        fizzler);
};

::PBench.Fizzler.Predicate.PrintHasFizzled <- function(fizzler) {
    ::PBench.Fizzler.Predicate.PrintBoolPredicate(
        "PrintHasFizzled",
        ::PBench.Fizzler.Predicate.HasFizzled(fizzler),
        fizzler);
};

::PBench.Fizzler.PrintFizzlers <- function() {
    local count = 0;
    local fizzler = null;

    while ((fizzler = Entities.FindByClassname(
        fizzler,
        ::PBench.Fizzler.Classname)) != null) {
            printl("PBench fizzler: present entity_index="
                + ::PBench.Fizzler.GetEntityIndex(fizzler)
                + " classname=" + ::PBench.Fizzler.GetEntityClassname(fizzler)
                + " origin="
                + ::PBench.Fizzler.VectorStr(
                    ::PBench.Fizzler.GetEntityOrigin(fizzler)));
        count += 1;
    }

    printl("PBench fizzler: count = " + count);
};

::PBench.Fizzler.Help <- function() {
    printl("PBench fizzler device loaded.");
    printl("Try:");
    printl("script PBench.Fizzler.PrintFizzlers()");
};

::PBench.Fizzler.Output.Setup();
::PBench.Fizzler.Help();

printl("********** PBench Fizzler **********");
