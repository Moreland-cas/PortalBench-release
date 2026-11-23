printl("********** PBench Pedestal **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Pedestal" in ::PBench)) {
    ::PBench.Pedestal <- {};
}
else {
    ::PBench.Pedestal = {};
}

::PBench.Pedestal.Predicate <- {};
::PBench.Pedestal.Output <- {};

::PBench.Pedestal.Classname <- "prop_button";

::PBench.Device.AttachState(::PBench.Pedestal, "Pedestal", {});

::PBench.Pedestal.EntityDefaults <- {
    pressed = false,
    has_been_pressed = false
};
::PBench.Pedestal.EntityStates <- {};

::PBench.Pedestal.EnsureEntityState <- function(targetname, classname = "prop_button", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Pedestal, targetname, classname, category);
};

::PBench.Pedestal.SetEntityValue <- function(targetname, key, value, classname = "prop_button") {
    return ::PBench.Device.SetEntityValue(::PBench.Pedestal, targetname, key, value, classname);
};

::PBench.Pedestal.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Pedestal, ent, key, value, "prop_button");
};

::PBench.Pedestal.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Pedestal.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Pedestal.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Pedestal.GetEntityIndex <- function(ent) {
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

::PBench.Pedestal.GetEntityClassname <- function(ent) {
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

::PBench.Pedestal.GetEntityName <- function(ent) {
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

::PBench.Pedestal.GetEntityOrigin <- function(ent) {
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

::PBench.Pedestal.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Pedestal.Str(
        ::PBench.Pedestal.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Pedestal.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Pedestal.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Pedestal.IsPedestalEntity <- function(ent) {
    return ::PBench.Pedestal.GetEntityClassname(ent)
        == ::PBench.Pedestal.Classname;
};


::PBench.Pedestal.Output.OnPressed <- function() {
    local pedestal = ::PBench.Pedestal.GetCaller();
    ::PBench.Pedestal.SetEntityValueByEnt(pedestal, "pressed", true);
    ::PBench.Pedestal.SetEntityValueByEnt(
        pedestal,
        "has_been_pressed",
        true);
    ::PBench.Device.PrintOutputEvent("pedestal", "OnPressed", pedestal);
};

::PBench.Pedestal.Output.OnButtonReset <- function() {
    local pedestal = ::PBench.Pedestal.GetCaller();
    ::PBench.Pedestal.SetEntityValueByEnt(pedestal, "pressed", false);
    ::PBench.Device.PrintOutputEvent("pedestal", "OnButtonReset", pedestal);
};

::PBench.Pedestal.Output.MarkTracked <- function(pedestal) {
    try {
        pedestal.ValidateScriptScope();
        local scope = pedestal.GetScriptScope();
        if ("PBenchPedestalTracked" in scope) {
            return false;
        }
        scope.PBenchPedestalTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.Pedestal.Output.ConnectPedestal <- function(pedestal) {
    ::ppmod.addscript(pedestal, "OnPressed", function() {
        ::PBench.Pedestal.Output.OnPressed();
    });
    ::ppmod.addscript(pedestal, "OnButtonReset", function() {
        ::PBench.Pedestal.Output.OnButtonReset();
    });
};

::PBench.Pedestal.Output.Setup <- function(verbose = true) {
    local count = 0;
    local pedestal = null;

    while ((pedestal = Entities.FindByClassname(
        pedestal,
        ::PBench.Pedestal.Classname)) != null) {
        if (!::PBench.Pedestal.Output.MarkTracked(pedestal)) {
            continue;
        }

        try {
            ::PBench.Pedestal.Output.ConnectPedestal(pedestal);
            count += 1;
        }
        catch (e) {
            printl("PBench pedestal trigger warning: failed to connect outputs: " + e);
        }
    }

    if (verbose) {
        printl("PBench pedestal trigger connected: " + count
            + " new pedestals");
    }
    return count;
};

::PBench.Pedestal.Predicate.IsPressed <- function(pedestal) {
    if (typeof pedestal == "string") {
        return ::PBench.Device.GetEntityValue(
            ::PBench.Pedestal,
            pedestal,
            "pressed",
            false);
    }
    return ::PBench.Device.GetEntityValueByEnt(
        ::PBench.Pedestal,
        pedestal,
        "pressed",
        false);
};

::PBench.Pedestal.Predicate.HasBeenPressed <- function(pedestal) {
    if (typeof pedestal == "string") {
        return ::PBench.Device.GetEntityValue(
            ::PBench.Pedestal,
            pedestal,
            "has_been_pressed",
            false);
    }
    return ::PBench.Device.GetEntityValueByEnt(
        ::PBench.Pedestal,
        pedestal,
        "has_been_pressed",
        false);
};

::PBench.Pedestal.Predicate.IsAnyPressed <- function() {
    foreach (targetname, state in ::PBench.Pedestal.EntityStates) {
        if ("pressed" in state && state.pressed) {
            return true;
        }
    }
    return false;
};

::PBench.Pedestal.Predicate.PrintIsPressed <- function(pedestal) {
    local extra = "\"result\":" + ::PBench.Pedestal.BoolJson(
        ::PBench.Pedestal.Predicate.IsPressed(
            ::PBench.Pedestal.GetEntityName(pedestal)));
    extra += ",\"pedestal_entity\":"
        + ::PBench.Pedestal.EntityToJson(pedestal);
    extra += ",\"predicate_name\":"
        + ::PBench.Pedestal.Str("PrintIsPressed");
    extra += ",\"predicate_entity\":"
        + ::PBench.Pedestal.Str(::PBench.Pedestal.GetEntityName(pedestal));
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Pedestal.Predicate.PrintHasBeenPressed <- function(pedestal) {
    local extra = "\"result\":" + ::PBench.Pedestal.BoolJson(
        ::PBench.Pedestal.Predicate.HasBeenPressed(
            ::PBench.Pedestal.GetEntityName(pedestal)));
    extra += ",\"pedestal_entity\":"
        + ::PBench.Pedestal.EntityToJson(pedestal);
    extra += ",\"predicate_name\":"
        + ::PBench.Pedestal.Str("PrintHasBeenPressed");
    extra += ",\"predicate_entity\":"
        + ::PBench.Pedestal.Str(::PBench.Pedestal.GetEntityName(pedestal));
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Pedestal.Predicate.PrintIsAnyPressed <- function() {
    local extra = "\"result\":" + ::PBench.Pedestal.BoolJson(
        ::PBench.Pedestal.Predicate.IsAnyPressed());
    extra += ",\"predicate_name\":"
        + ::PBench.Pedestal.Str("PrintIsAnyPressed");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Pedestal.PrintPedestals <- function() {
    local count = 0;
    local pedestal = null;

    while ((pedestal = Entities.FindByClassname(
        pedestal,
        ::PBench.Pedestal.Classname)) != null) {
            printl("PBench pedestal: present entity_index="
                + ::PBench.Pedestal.GetEntityIndex(pedestal)
                + " classname=" + ::PBench.Pedestal.GetEntityClassname(pedestal)
                + " origin="
                + ::PBench.Pedestal.VectorStr(
                    ::PBench.Pedestal.GetEntityOrigin(pedestal)));
        count += 1;
    }

    printl("PBench pedestal: count = " + count);
};

::PBench.Pedestal.Help <- function() {
    printl("PBench pedestal device loaded.");
    printl("Try:");
    printl("script PBench.Pedestal.Predicate.PrintIsAnyPressed()");
    printl("script PBench.Pedestal.PrintPedestals()");
};

::PBench.Pedestal.Output.Setup();
::PBench.Pedestal.Help();

printl("********** PBench Pedestal **********");
