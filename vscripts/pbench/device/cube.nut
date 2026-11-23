printl("********** PBench Cube **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Cube" in ::PBench)) {
    ::PBench.Cube <- {};
}
else {
    ::PBench.Cube = {};
}

::PBench.Cube.Predicate <- {};
::PBench.Cube.Output <- {};


::PBench.Device.AttachState(::PBench.Cube, "Cube", {});

::PBench.Cube.EntityDefaults <- {
    held = false,
    destroyed = false,
    destroyed_reason = "",
    painted = false,
    powered = false
};
::PBench.Cube.EntityStates <- {};

::PBench.Cube.EnsureEntityState <- function(targetname, classname = "prop_weighted_cube", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Cube, targetname, classname, category);
};

::PBench.Cube.SetEntityValue <- function(targetname, key, value, classname = "prop_weighted_cube") {
    return ::PBench.Device.SetEntityValue(::PBench.Cube, targetname, key, value, classname);
};

::PBench.Cube.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.Cube, ent, key, value, "prop_weighted_cube");
};

::PBench.Cube.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Cube.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Cube.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.Cube.GetEntityIndex <- function(ent) {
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

::PBench.Cube.GetEntityClassname <- function(ent) {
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

::PBench.Cube.GetEntityOrigin <- function(ent) {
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

::PBench.Cube.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }

    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Cube.Str(::PBench.Cube.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Cube.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.Cube.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Cube.IsWeightedCubeEntity <- function(ent) {
    return ::PBench.Cube.GetEntityClassname(ent) == "prop_weighted_cube";
};

::PBench.Cube.OnSeen <- function(id, ent = null, spec = null) {
    if (!("Seen" in ::PBench)) {
        return false;
    }
    return ::PBench.Seen.Mark(id);
};


::PBench.Cube.Output.OnPickup <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "held", true);
    ::PBench.Cube.SetEntityValueByEnt(cube, "destroyed", false);
    ::PBench.Device.PrintOutputEvent("cube", "OnPlayerPickup", cube);
};

::PBench.Cube.Output.OnDrop <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "held", false);
    ::PBench.Device.PrintOutputEvent("cube", "OnPhysGunDrop", cube);
};

::PBench.Cube.Output.OnFizzled <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "held", false);
    ::PBench.Cube.SetEntityValueByEnt(cube, "destroyed", true);
    ::PBench.Cube.SetEntityValueByEnt(cube, "destroyed_reason", "fizzled");
    ::PBench.Device.PrintOutputEvent("cube", "OnFizzled", cube);
    ::PBench.Cube.Output.RefreshTracking(false);
};

::PBench.Cube.Output.OnOutOfWorld <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "held", false);
    ::PBench.Cube.SetEntityValueByEnt(cube, "destroyed", true);
    ::PBench.Cube.SetEntityValueByEnt(cube, "destroyed_reason", "out_of_world");
    ::PBench.Device.PrintOutputEvent("cube", "OnOutOfWorld", cube);
    ::PBench.Cube.Output.RefreshTracking(false);
};

::PBench.Cube.Output.OnPainted <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "painted", true);
    ::PBench.Device.PrintOutputEvent("cube", "OnPainted", cube);
};

::PBench.Cube.Output.OnPowered <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "powered", true);
    ::PBench.Device.PrintOutputEvent("cube", "OnPowered", cube);
};

::PBench.Cube.Output.OnUnpowered <- function() {
    local cube = ::PBench.Cube.GetCaller();
    ::PBench.Cube.SetEntityValueByEnt(cube, "powered", false);
    ::PBench.Device.PrintOutputEvent("cube", "OnUnpowered", cube);
};

::PBench.Cube.Output.MarkTracked <- function(cube) {
    try {
        cube.ValidateScriptScope();
        local scope = cube.GetScriptScope();
        if ("PBenchCubeTracked" in scope) {
            return false;
        }
        scope.PBenchCubeTracked <- true;
        return true;
    }
    catch (e) {
    }

    return true;
};

::PBench.Cube.Output.ConnectCube <- function(cube) {
    ::ppmod.addscript(cube, "OnPlayerPickup", function() {
        ::PBench.Cube.Output.OnPickup();
    });
    ::ppmod.addscript(cube, "OnPhysGunDrop", function() {
        ::PBench.Cube.Output.OnDrop();
    });
    ::ppmod.addscript(cube, "OnFizzled", function() {
        ::PBench.Cube.Output.OnFizzled();
    });
    ::ppmod.addscript(cube, "OnOutOfWorld", function() {
        ::PBench.Cube.Output.OnOutOfWorld();
    });
    ::ppmod.addscript(cube, "OnPainted", function() {
        ::PBench.Cube.Output.OnPainted();
    });
    ::ppmod.addscript(cube, "OnPowered", function() {
        ::PBench.Cube.Output.OnPowered();
    });
    ::ppmod.addscript(cube, "OnUnpowered", function() {
        ::PBench.Cube.Output.OnUnpowered();
    });
};

::PBench.Cube.Output.RefreshTracking <- function(verbose = true) {
    local count = 0;
    local cube = null;

    while ((cube = Entities.FindByClassname(cube, "prop_weighted_cube")) != null) {
        if (!::PBench.Cube.Output.MarkTracked(cube)) {
            continue;
        }

        try {
            ::PBench.Cube.Output.ConnectCube(cube);
            count += 1;
        }
        catch (e) {
            printl("PBench cube trigger warning: failed to connect cube outputs: " + e);
        }
    }

    if (verbose) {
        printl("PBench cube trigger connected: " + count + " new weighted cubes");
    }
    return count;
};

::PBench.Cube.Output.Setup <- function() {
    return ::PBench.Cube.Output.RefreshTracking(true);
};

::PBench.Cube.Predicate.GetHeldEntity <- function(agent = null) {
    ::PBench.Cube.Output.RefreshTracking(false);

    foreach (targetname, state in ::PBench.Cube.EntityStates) {
        if ("held" in state && state.held) {
            return ::PBench.Cube.Predicate.FindByName(targetname);
        }
    }
    return null;
};

::PBench.Cube.Predicate.IsWeightedCube <- function(ent) {
    return ::PBench.Cube.IsWeightedCubeEntity(ent);
};

::PBench.Cube.Predicate.IsHoldingWeightedCube <- function(agent = null) {
    local heldEnt = ::PBench.Cube.Predicate.GetHeldEntity(agent);
    return ::PBench.Cube.Predicate.IsWeightedCube(heldEnt);
};

::PBench.Cube.Predicate.IsHeld <- function(cube = null) {
    if (cube == null) {
        local heldEnt = ::PBench.Cube.Predicate.GetHeldEntity(null);
        return ::PBench.Cube.Predicate.IsWeightedCube(heldEnt);
    }
    if (typeof cube == "string") {
        return ::PBench.Device.GetEntityValue(
            ::PBench.Cube,
            cube,
            "held",
            false);
    }

    return ::PBench.Device.GetEntityValueByEnt(
        ::PBench.Cube,
        cube,
        "held",
        false);
};

::PBench.Cube.Predicate.FindByName <- function(targetname) {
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

::PBench.Cube.Predicate.BBoxIntersects <- function(entA, entB) {
    if (entA == null || entB == null) {
        return false;
    }
    try {
        if ("ppmod" in getroottable() && "intersect" in ppmod) {
            return ppmod.intersect(entA, entB);
        }
    }
    catch (e) {
    }
    return false;
};

::PBench.Cube.Predicate.IsOnButton <- function(cubeName, buttonName) {
    local cube = ::PBench.Cube.Predicate.FindByName(cubeName);
    if (cube == null || ::PBench.Cube.Predicate.IsHeld(cube)) {
        return false;
    }

    if ("Button" in ::PBench
        && "Predicate" in ::PBench.Button
        && "IsPressed" in ::PBench.Button.Predicate) {
        if (!::PBench.Button.Predicate.IsPressed(buttonName)) {
            return false;
        }
    }
    else {
        return false;
    }

    local button = ::PBench.Cube.Predicate.FindByName(buttonName);
    return ::PBench.Cube.Predicate.BBoxIntersects(cube, button);
};

::PBench.Cube.Predicate.IsPainted <- function(cube) {
    if (typeof cube == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Cube, cube, "painted", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Cube, cube, "painted", false);
};

::PBench.Cube.Predicate.IsPowered <- function(cube) {
    if (typeof cube == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Cube, cube, "powered", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Cube, cube, "powered", false);
};

::PBench.Cube.Predicate.IsDestroyed <- function(cube) {
    if (typeof cube == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.Cube, cube, "destroyed", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.Cube, cube, "destroyed", false);
};

::PBench.Cube.Predicate.PrintIsHoldingWeightedCube <- function(agent = null) {
    local heldEnt = ::PBench.Cube.Predicate.GetHeldEntity(agent);
    local result = ::PBench.Cube.Predicate.IsWeightedCube(heldEnt);
    local cubeEnt = null;
    if (result) {
        cubeEnt = heldEnt;
    }

    local extra = "\"result\":" + ::PBench.Cube.BoolJson(result);
    extra += ",\"method\":" + ::PBench.Cube.Str(result ? "entity_state" : "none");
    extra += ",\"weighted_cube_entity\":" + ::PBench.Cube.EntityToJson(cubeEnt);
    extra += ",\"held_entity\":" + ::PBench.Cube.EntityToJson(heldEnt);
    extra += ",\"predicate_name\":"
        + ::PBench.Cube.Str("PrintIsHoldingWeightedCube");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Cube.Predicate.PrintIsHeld <- function(cube = null) {
    local result = ::PBench.Cube.Predicate.IsHeld(cube);
    local heldEnt = ::PBench.Cube.Predicate.GetHeldEntity(null);
    local extra = "\"result\":" + ::PBench.Cube.BoolJson(result);
    extra += ",\"cube_entity\":" + ::PBench.Cube.EntityToJson(cube);
    extra += ",\"held_entity\":" + ::PBench.Cube.EntityToJson(heldEnt);
    extra += ",\"predicate_name\":" + ::PBench.Cube.Str("PrintIsHeld");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Cube.Predicate.PrintBoolCubePredicate <- function(printId, result, cube) {
    local extra = "\"result\":" + ::PBench.Cube.BoolJson(result);
    extra += ",\"cube_entity\":" + ::PBench.Cube.EntityToJson(cube);
    extra += ",\"predicate_name\":" + ::PBench.Cube.Str(printId);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Cube.Predicate.PrintIsPainted <- function(cube) {
    ::PBench.Cube.Predicate.PrintBoolCubePredicate(
        "PrintIsPainted",
        ::PBench.Cube.Predicate.IsPainted(cube),
        cube);
};

::PBench.Cube.Predicate.PrintIsPowered <- function(cube) {
    ::PBench.Cube.Predicate.PrintBoolCubePredicate(
        "PrintIsPowered",
        ::PBench.Cube.Predicate.IsPowered(cube),
        cube);
};

::PBench.Cube.Predicate.PrintIsDestroyed <- function(cube) {
    ::PBench.Cube.Predicate.PrintBoolCubePredicate(
        "PrintIsDestroyed",
        ::PBench.Cube.Predicate.IsDestroyed(cube),
        cube);
};

::PBench.Cube.PrintWeightedCubes <- function() {
    local count = 0;
    local cube = null;

    while ((cube = Entities.FindByClassname(cube, "prop_weighted_cube")) != null) {
            printl("PBench cube: present entity_index=" + ::PBench.Cube.GetEntityIndex(cube)
                + " classname=" + ::PBench.Cube.GetEntityClassname(cube)
                + " origin=" + ::PBench.Cube.VectorStr(::PBench.Cube.GetEntityOrigin(cube)));
        count += 1;
    }

    printl("PBench cube: weighted cube count = " + count);
};

::PBench.Cube.Help <- function() {
    printl("PBench cube device loaded.");
    printl("Try:");
    printl("script PBench.Cube.Output.RefreshTracking()");
    printl("script PBench.Cube.Predicate.PrintIsHoldingWeightedCube()");
    printl("script PBench.Cube.Predicate.PrintIsHeld()");
    printl("script PBench.Cube.PrintWeightedCubes()");
};

::PBench.Cube.Output.Setup();
::PBench.Cube.Help();

printl("********** PBench Cube **********");
