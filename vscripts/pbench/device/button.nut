printl("********** PBench Button **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Button" in ::PBench)) {
    ::PBench.Button <- {};
}
else {
    ::PBench.Button = {};
}

::PBench.Button.Predicate <- {};
::PBench.Button.Output <- {};


::PBench.Button.ClassKinds <- {
    prop_floor_button = "floor",
    prop_floor_cube_button = "cube",
    prop_floor_ball_button = "ball"
};

::PBench.Device.AttachState(::PBench.Button, "Button", {});

::PBench.Button.EntityDefaults <- {
    pressed = false
};
::PBench.Button.EntityStates <- {};

::PBench.Button.EnsureEntityState <- function(targetname, classname = "prop_floor_button", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Button, targetname, classname, category);
};

::PBench.Button.SetEntityValue <- function(targetname, key, value, classname = "prop_floor_button") {
    return ::PBench.Device.SetEntityValue(::PBench.Button, targetname, key, value, classname);
};

::PBench.Button.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Button, ent, key, value);
};

::PBench.Button.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Button.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Button.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Button.GetEntityIndex <- function(ent) {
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

::PBench.Button.GetEntityClassname <- function(ent) {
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

::PBench.Button.GetEntityOrigin <- function(ent) {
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

::PBench.Button.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Button.Str(::PBench.Button.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Button.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Button.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Button.GetKind <- function(button) {
    local classname = ::PBench.Button.GetEntityClassname(button);
    if (classname in ::PBench.Button.ClassKinds) {
        return ::PBench.Button.ClassKinds[classname];
    }
    return "unknown";
};

::PBench.Button.IsButtonEntity <- function(ent) {
    return ::PBench.Button.GetEntityClassname(ent) in ::PBench.Button.ClassKinds;
};

::PBench.Button.Output.OnPressed <- function() {
    local button = ::PBench.Button.GetCaller();
    ::PBench.Button.SetEntityValueByEnt(button, "pressed", true);
    ::PBench.Device.PrintOutputEvent("button", "OnPressed", button);
};

::PBench.Button.Output.OnUnPressed <- function() {
    local button = ::PBench.Button.GetCaller();
    ::PBench.Button.SetEntityValueByEnt(button, "pressed", false);
    ::PBench.Device.PrintOutputEvent("button", "OnUnPressed", button);
};

::PBench.Button.Output.MarkTracked <- function(button) {
    try {
        button.ValidateScriptScope();
        local scope = button.GetScriptScope();
        if ("PBenchButtonTracked" in scope) {
            return false;
        }
        scope.PBenchButtonTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.Button.Output.ConnectButton <- function(button) {
    ::ppmod.addscript(button, "OnPressed", function() {
        ::PBench.Button.Output.OnPressed();
    });
    ::ppmod.addscript(button, "OnUnPressed", function() {
        ::PBench.Button.Output.OnUnPressed();
    });
};

::PBench.Button.Output.Setup <- function(verbose = true) {
    local count = 0;

    foreach (classname, kind in ::PBench.Button.ClassKinds) {
        local button = null;
        while ((button = Entities.FindByClassname(button, classname)) != null) {
            if (!::PBench.Button.Output.MarkTracked(button)) {
                continue;
            }

            try {
                ::PBench.Button.Output.ConnectButton(button);
                count += 1;
            }
            catch (e) {
                printl("PBench button trigger warning: failed to connect outputs: " + e);
            }
        }
    }

    if (verbose) {
        printl("PBench button trigger connected: " + count
            + " new buttons");
    }
    return count;
};

::PBench.Button.Predicate.IsPressed <- function(button) {
    if (typeof button == "string") {
        local classname = ::PBench.Button.Predicate.GetClassForTarget(button);
        if (classname == "prop_button"
            && "Pedestal" in ::PBench
            && "Predicate" in ::PBench.Pedestal
            && "IsPressed" in ::PBench.Pedestal.Predicate) {
            return ::PBench.Pedestal.Predicate.IsPressed(button);
        }

        return ::PBench.Device.GetEntityValue(
            ::PBench.Button,
            button,
            "pressed",
            false);
    }

    return ::PBench.Device.GetEntityValueByEnt(
        ::PBench.Button,
        button,
        "pressed",
        false);
};

::PBench.Button.Predicate.FindByName <- function(targetname) {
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

::PBench.Button.Predicate.GetClassForTarget <- function(targetname) {
    if ("MapEntity" in ::PBench && "GetClass" in ::PBench.MapEntity) {
        return ::PBench.MapEntity.GetClass(targetname);
    }
    return "";
};

::PBench.Button.Predicate.IsAnyPressed <- function() {
    foreach (targetname, state in ::PBench.Button.EntityStates) {
        if ("pressed" in state && state.pressed) {
            return true;
        }
    }
    return false;
};

::PBench.Button.Predicate.IsKind <- function(button, kind) {
    return ::PBench.Button.GetKind(button) == kind;
};

::PBench.Button.Predicate.IsFloorButton <- function(button) {
    return ::PBench.Button.Predicate.IsKind(button, "floor");
};

::PBench.Button.Predicate.IsCubeButton <- function(button) {
    return ::PBench.Button.Predicate.IsKind(button, "cube");
};

::PBench.Button.Predicate.IsBallButton <- function(button) {
    return ::PBench.Button.Predicate.IsKind(button, "ball");
};

::PBench.Button.Predicate.PrintBoolPredicate <- function(printId, result, button) {
    local extra = "\"result\":" + ::PBench.Button.BoolJson(result);
    extra += ",\"button_kind\":" + ::PBench.Button.Str(::PBench.Button.GetKind(button));
    extra += ",\"button_entity\":" + ::PBench.Button.EntityToJson(button);
    extra += ",\"predicate_name\":" + ::PBench.Button.Str(printId);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Button.Predicate.PrintIsPressed <- function(button) {
    ::PBench.Button.Predicate.PrintBoolPredicate(
        "PrintIsPressed",
        ::PBench.Button.Predicate.IsPressed(button),
        button);
};

::PBench.Button.Predicate.PrintIsAnyPressed <- function() {
    local extra = "\"result\":" + ::PBench.Button.BoolJson(
        ::PBench.Button.Predicate.IsAnyPressed());
    extra += ",\"predicate_name\":"
        + ::PBench.Button.Str("PrintIsAnyPressed");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Button.PrintButtons <- function() {
    local count = 0;

    foreach (classname, kind in ::PBench.Button.ClassKinds) {
        local button = null;
        while ((button = Entities.FindByClassname(button, classname)) != null) {
            printl("PBench button: present kind=" + ::PBench.Button.GetKind(button)
                + " entity_index=" + ::PBench.Button.GetEntityIndex(button)
                + " classname=" + ::PBench.Button.GetEntityClassname(button)
                + " origin="
                + ::PBench.Button.VectorStr(::PBench.Button.GetEntityOrigin(button)));
            count += 1;
        }
    }

    printl("PBench button: count = " + count);
};

::PBench.Button.Help <- function() {
    printl("PBench button device loaded.");
    printl("Try:");
    printl("script PBench.Button.Predicate.PrintIsAnyPressed()");
    printl("script PBench.Button.PrintButtons()");
};

::PBench.Button.Output.Setup();
::PBench.Button.Help();

printl("********** PBench Button **********");
