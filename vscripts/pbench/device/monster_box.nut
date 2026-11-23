printl("********** PBench MonsterBox **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("MonsterBox" in ::PBench)) {
    ::PBench.MonsterBox <- {};
}
else {
    ::PBench.MonsterBox = {};
}

::PBench.MonsterBox.Predicate <- {};
::PBench.MonsterBox.Output <- {};


::PBench.MonsterBox.Classnames <- [
    "prop_monster_box"
];

::PBench.Device.AttachState(::PBench.MonsterBox, "MonsterBox", {});

::PBench.MonsterBox.EntityDefaults <- {
    held = false,
    destroyed = false,
    destroyed_reason = "",
    painted = false,
    powered = false
};
::PBench.MonsterBox.EntityStates <- {};

::PBench.MonsterBox.EnsureEntityState <- function(targetname, classname = "prop_monster_box", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.MonsterBox, targetname, classname, category);
};

::PBench.MonsterBox.SetEntityValue <- function(targetname, key, value, classname = "prop_monster_box") {
    return ::PBench.Device.SetEntityValue(::PBench.MonsterBox, targetname, key, value, classname);
};

::PBench.MonsterBox.SetEntityValueByEnt <- function(ent, key, value) {
    return ::PBench.Device.SetEntityValueByEnt(::PBench.MonsterBox, ent, key, value);
};

::PBench.MonsterBox.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.MonsterBox.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.MonsterBox.GetCaller <- function() {
    if ("caller" in getroottable()) {
        return caller;
    }
    return null;
};

::PBench.MonsterBox.GetEntityIndex <- function(ent) {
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

::PBench.MonsterBox.GetEntityClassname <- function(ent) {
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

::PBench.MonsterBox.GetEntityOrigin <- function(ent) {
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

::PBench.MonsterBox.EntityToJson <- function(ent) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.ToCompactJson(ent);
    }
    if (ent == null) {
        return "null";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.MonsterBox.Str(::PBench.MonsterBox.GetEntityClassname(ent));
    json += ",\"entity_index\":" + ::PBench.MonsterBox.GetEntityIndex(ent);
    json += "}";
    return json;
};

::PBench.MonsterBox.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.MonsterBox.IsMonsterBoxEntity <- function(ent) {
    local classname = ::PBench.MonsterBox.GetEntityClassname(ent);
    foreach (boxClassname in ::PBench.MonsterBox.Classnames) {
        if (classname == boxClassname) {
            return true;
        }
    }
    return false;
};


::PBench.MonsterBox.Output.OnPickup <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "held", true);
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "destroyed", false);
    ::PBench.Device.PrintOutputEvent("monster_box", "OnPlayerPickup", box);
};

::PBench.MonsterBox.Output.OnDrop <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "held", false);
    ::PBench.Device.PrintOutputEvent("monster_box", "OnPhysGunDrop", box);
};

::PBench.MonsterBox.Output.OnFizzled <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "held", false);
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "destroyed", true);
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "destroyed_reason", "fizzled");
    ::PBench.Device.PrintOutputEvent("monster_box", "OnFizzled", box);
    ::PBench.MonsterBox.Output.RefreshTracking(false);
};

::PBench.MonsterBox.Output.OnOutOfWorld <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "held", false);
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "destroyed", true);
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "destroyed_reason", "out_of_world");
    ::PBench.Device.PrintOutputEvent("monster_box", "OnOutOfWorld", box);
    ::PBench.MonsterBox.Output.RefreshTracking(false);
};

::PBench.MonsterBox.Output.OnPainted <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "painted", true);
    ::PBench.Device.PrintOutputEvent("monster_box", "OnPainted", box);
};

::PBench.MonsterBox.Output.OnPowered <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "powered", true);
    ::PBench.Device.PrintOutputEvent("monster_box", "OnPowered", box);
};

::PBench.MonsterBox.Output.OnUnpowered <- function() {
    local box = ::PBench.MonsterBox.GetCaller();
    ::PBench.MonsterBox.SetEntityValueByEnt(box, "powered", false);
    ::PBench.Device.PrintOutputEvent("monster_box", "OnUnpowered", box);
};

::PBench.MonsterBox.Output.MarkTracked <- function(box) {
    try {
        box.ValidateScriptScope();
        local scope = box.GetScriptScope();
        if ("PBenchMonsterBoxTracked" in scope) {
            return false;
        }
        scope.PBenchMonsterBoxTracked <- true;
        return true;
    }
    catch (e) {
    }
    return true;
};

::PBench.MonsterBox.Output.ConnectBox <- function(box) {
    ::ppmod.addscript(box, "OnPlayerPickup", function() {
        ::PBench.MonsterBox.Output.OnPickup();
    });
    ::ppmod.addscript(box, "OnPhysGunDrop", function() {
        ::PBench.MonsterBox.Output.OnDrop();
    });
    ::ppmod.addscript(box, "OnFizzled", function() {
        ::PBench.MonsterBox.Output.OnFizzled();
    });
    ::ppmod.addscript(box, "OnOutOfWorld", function() {
        ::PBench.MonsterBox.Output.OnOutOfWorld();
    });
    ::ppmod.addscript(box, "OnPainted", function() {
        ::PBench.MonsterBox.Output.OnPainted();
    });
    ::ppmod.addscript(box, "OnPowered", function() {
        ::PBench.MonsterBox.Output.OnPowered();
    });
    ::ppmod.addscript(box, "OnUnpowered", function() {
        ::PBench.MonsterBox.Output.OnUnpowered();
    });
};

::PBench.MonsterBox.Output.RefreshTracking <- function(verbose = true) {
    local count = 0;

    foreach (boxClassname in ::PBench.MonsterBox.Classnames) {
        local box = null;
        while ((box = Entities.FindByClassname(box, boxClassname)) != null) {
            if (!::PBench.MonsterBox.Output.MarkTracked(box)) {
                continue;
            }

            try {
                ::PBench.MonsterBox.Output.ConnectBox(box);
                count += 1;
            }
            catch (e) {
                printl("PBench monster_box trigger warning: failed to connect outputs: " + e);
            }
        }
    }

    if (verbose) {
        printl("PBench monster_box trigger connected: " + count
            + " new boxes");
    }
    return count;
};

::PBench.MonsterBox.Output.Setup <- function() {
    return ::PBench.MonsterBox.Output.RefreshTracking(true);
};

::PBench.MonsterBox.Predicate.GetHeldEntity <- function(agent = null) {
    ::PBench.MonsterBox.Output.RefreshTracking(false);

    foreach (targetname, state in ::PBench.MonsterBox.EntityStates) {
        if ("held" in state && state.held) {
            return ::PBench.MonsterBox.Predicate.FindByName(targetname);
        }
    }
    return null;
};

::PBench.MonsterBox.Predicate.IsMonsterBox <- function(ent) {
    return ::PBench.MonsterBox.IsMonsterBoxEntity(ent);
};

::PBench.MonsterBox.Predicate.IsHoldingMonsterBox <- function(agent = null) {
    local heldEnt = ::PBench.MonsterBox.Predicate.GetHeldEntity(agent);
    return ::PBench.MonsterBox.Predicate.IsMonsterBox(heldEnt);
};

::PBench.MonsterBox.Predicate.FindByName <- function(targetname) {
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

::PBench.MonsterBox.Predicate.IsHeld <- function(box = null) {
    if (box == null) {
        local heldEnt = ::PBench.MonsterBox.Predicate.GetHeldEntity(null);
        return ::PBench.MonsterBox.Predicate.IsMonsterBox(heldEnt);
    }

    if (typeof box == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.MonsterBox, box, "held", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.MonsterBox, box, "held", false);
};

::PBench.MonsterBox.Predicate.BBoxIntersects <- function(entA, entB) {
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

::PBench.MonsterBox.Predicate.IsOnButton <- function(boxName, buttonName) {
    local box = ::PBench.MonsterBox.Predicate.FindByName(boxName);
    if (box == null || ::PBench.MonsterBox.Predicate.IsHeld(box)) {
        return false;
    }

    if (!("Button" in ::PBench)
        || !("Predicate" in ::PBench.Button)
        || !("IsPressed" in ::PBench.Button.Predicate)
        || !::PBench.Button.Predicate.IsPressed(buttonName)) {
        return false;
    }

    local button = ::PBench.MonsterBox.Predicate.FindByName(buttonName);
    return ::PBench.MonsterBox.Predicate.BBoxIntersects(box, button);
};

::PBench.MonsterBox.Predicate.IsPainted <- function(box) {
    if (typeof box == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.MonsterBox, box, "painted", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.MonsterBox, box, "painted", false);
};

::PBench.MonsterBox.Predicate.IsPowered <- function(box) {
    if (typeof box == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.MonsterBox, box, "powered", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.MonsterBox, box, "powered", false);
};

::PBench.MonsterBox.Predicate.IsDestroyed <- function(box) {
    if (typeof box == "string") {
        return ::PBench.Device.GetEntityValue(::PBench.MonsterBox, box, "destroyed", false);
    }
    return ::PBench.Device.GetEntityValueByEnt(::PBench.MonsterBox, box, "destroyed", false);
};

::PBench.MonsterBox.Predicate.PrintIsHoldingMonsterBox <- function(agent = null) {
    local heldEnt = ::PBench.MonsterBox.Predicate.GetHeldEntity(agent);
    local result = ::PBench.MonsterBox.Predicate.IsMonsterBox(heldEnt);
    local boxEnt = null;
    if (result) {
        boxEnt = heldEnt;
    }

    local extra = "\"result\":" + ::PBench.MonsterBox.BoolJson(result);
    extra += ",\"method\":" + ::PBench.MonsterBox.Str(result ? "entity_state" : "none");
    extra += ",\"monster_box_entity\":" + ::PBench.MonsterBox.EntityToJson(boxEnt);
    extra += ",\"held_entity\":" + ::PBench.MonsterBox.EntityToJson(heldEnt);
    extra += ",\"predicate_name\":"
        + ::PBench.MonsterBox.Str("PrintIsHoldingMonsterBox");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.MonsterBox.Predicate.PrintIsHeld <- function(box = null) {
    local result = ::PBench.MonsterBox.Predicate.IsHeld(box);
    local heldEnt = ::PBench.MonsterBox.Predicate.GetHeldEntity(null);
    local extra = "\"result\":" + ::PBench.MonsterBox.BoolJson(result);
    extra += ",\"monster_box_entity\":" + ::PBench.MonsterBox.EntityToJson(box);
    extra += ",\"held_entity\":"
        + ::PBench.MonsterBox.EntityToJson(heldEnt);
    extra += ",\"predicate_name\":"
        + ::PBench.MonsterBox.Str("PrintIsHeld");
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.MonsterBox.Predicate.PrintBoolPredicate <- function(printId, result, box) {
    local extra = "\"result\":" + ::PBench.MonsterBox.BoolJson(result);
    extra += ",\"monster_box_entity\":" + ::PBench.MonsterBox.EntityToJson(box);
    extra += ",\"predicate_name\":" + ::PBench.MonsterBox.Str(printId);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.MonsterBox.Predicate.PrintIsPainted <- function(box) {
    ::PBench.MonsterBox.Predicate.PrintBoolPredicate(
        "PrintIsPainted",
        ::PBench.MonsterBox.Predicate.IsPainted(box),
        box);
};

::PBench.MonsterBox.Predicate.PrintIsPowered <- function(box) {
    ::PBench.MonsterBox.Predicate.PrintBoolPredicate(
        "PrintIsPowered",
        ::PBench.MonsterBox.Predicate.IsPowered(box),
        box);
};

::PBench.MonsterBox.Predicate.PrintIsDestroyed <- function(box) {
    ::PBench.MonsterBox.Predicate.PrintBoolPredicate(
        "PrintIsDestroyed",
        ::PBench.MonsterBox.Predicate.IsDestroyed(box),
        box);
};

::PBench.MonsterBox.PrintMonsterBoxes <- function() {
    local count = 0;

    foreach (boxClassname in ::PBench.MonsterBox.Classnames) {
        local box = null;
        while ((box = Entities.FindByClassname(box, boxClassname)) != null) {
            printl("PBench monster_box: present entity_index="
                + ::PBench.MonsterBox.GetEntityIndex(box)
                + " classname=" + ::PBench.MonsterBox.GetEntityClassname(box)
                + " origin="
                + ::PBench.MonsterBox.VectorStr(::PBench.MonsterBox.GetEntityOrigin(box)));
            count += 1;
        }
    }

    printl("PBench monster_box: count = " + count);
};

::PBench.MonsterBox.Help <- function() {
    printl("PBench monster_box device loaded.");
    printl("Try:");
    printl("script PBench.MonsterBox.Output.RefreshTracking()");
    printl("script PBench.MonsterBox.Predicate.PrintIsHoldingMonsterBox()");
    printl("script PBench.MonsterBox.Predicate.PrintIsHeld()");
    printl("script PBench.MonsterBox.PrintMonsterBoxes()");
};

::PBench.MonsterBox.Output.Setup();
::PBench.MonsterBox.Help();

printl("********** PBench MonsterBox **********");
