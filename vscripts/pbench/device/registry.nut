printl("********** PBench Device Registry **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Device" in ::PBench)) {
    ::PBench.Device <- {};
}
else {
    ::PBench.Device = {};
}

::PBench.Device.ClassPredicateRoots <- {
    prop_weighted_cube = "Cube",
    prop_monster_box = "MonsterBox",
    npc_portal_turret_floor = "Turret",
    prop_floor_button = "Button",
    prop_floor_cube_button = "Button",
    prop_floor_ball_button = "Button",
    prop_button = "Pedestal",
    prop_laser_catcher = "Laser",
    prop_laser_relay = "Laser",
    trigger_portal_cleanser = "Fizzler",
    prop_testchamber_door = "Door",
    prop_portal = "Portal",
    pbench_plane = "Plane",
    pbench_volume = "Volume"
};

::PBench.Device.States <- {};
::PBench.Device.StateDefaults <- {};

::PBench.Device.DefaultValue <- function(value) {
    if (typeof value == "table") {
        return {};
    }
    if (typeof value == "array") {
        return [];
    }
    return value;
};

::PBench.Device.ResetTable <- function(tbl) {
    local keys = [];
    foreach (key, value in tbl) {
        keys.append(key);
    }
    foreach (key in keys) {
        tbl.rawdelete(key);
    }
};

::PBench.Device.ApplyStateDefaults <- function(deviceName) {
    if (!(deviceName in ::PBench.Device.States)) {
        ::PBench.Device.States.rawset(deviceName, {});
    }
    local state = ::PBench.Device.States[deviceName];
    ::PBench.Device.ResetTable(state);
    if (deviceName in ::PBench.Device.StateDefaults) {
        foreach (key, value in ::PBench.Device.StateDefaults[deviceName]) {
            state.rawset(key, ::PBench.Device.DefaultValue(value));
        }
    }
    return state;
};

::PBench.Device.ResetStates <- function() {
    foreach (deviceName, defaults in ::PBench.Device.StateDefaults) {
        ::PBench.Device.ApplyStateDefaults(deviceName);
    }
};

::PBench.Device.AttachState <- function(owner, deviceName, defaults) {
    ::PBench.Device.StateDefaults.rawset(deviceName, defaults);
    if (!(deviceName in ::PBench.Device.States)) {
        ::PBench.Device.States.rawset(deviceName, {});
    }
    local state = ::PBench.Device.ApplyStateDefaults(deviceName);
    if (!("State" in owner)) {
        owner.State <- state;
    }
    else {
        owner.State = state;
    }
    return state;
};

::PBench.Device.GetEntityName <- function(ent) {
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

::PBench.Device.GetEntityClassname <- function(ent) {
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

::PBench.Device.GetEntityIndex <- function(ent) {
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
        return -1;
    }
};

::PBench.Device.PrintOutputEvent <- function(deviceType, outputName, ent) {
    local extra = "\"device\":";
    if ("Json" in ::PBench && "String" in ::PBench.Json) {
        extra += ::PBench.Json.String(deviceType);
    }
    else {
        extra += "\"" + deviceType + "\"";
    }

    extra += ",\"trigger_entity\":"
        + ::PBench.Json.String(::PBench.Device.GetEntityName(ent));
    extra += ",\"trigger_entity_index\":"
        + ::PBench.Device.GetEntityIndex(ent);
    extra += ",\"trigger_prop_class\":"
        + ::PBench.Json.String(::PBench.Device.GetEntityClassname(ent));
    extra += ",\"trigger_function\":" + ::PBench.Json.String(outputName);
    if ("Segmentation" in ::PBench && "InstanceUid" in ::PBench.Segmentation) {
        local instanceUid = ::PBench.Segmentation.InstanceUid(ent);
        if (instanceUid != "") {
            extra += ",\"instance_uid\":" + ::PBench.Json.String(instanceUid);
        }
    }
    ::PBench.PrintEvent("event", extra);
    return true;
};

::PBench.Device.EnsureEntityState <- function(owner, targetname, classname = "", category = "") {
    if (targetname == null || targetname == "") {
        return null;
    }
    if (!("EntityStates" in owner)) {
        owner.EntityStates <- {};
    }
    if (!("EntityDefaults" in owner)) {
        owner.EntityDefaults <- {};
    }

    local item = null;
    if (!(targetname in owner.EntityStates)) {
        item = {
            targetname = targetname,
            classname = classname,
            category = category
        };
        owner.EntityStates.rawset(targetname, item);
    }
    else {
        item = owner.EntityStates[targetname];
        item.targetname = targetname;
        if (classname != "") {
            item.classname = classname;
        }
        if (category != "") {
            item.category = category;
        }
    }

    foreach (key, value in owner.EntityDefaults) {
        if (!(key in item)) {
            item.rawset(key, ::PBench.Device.DefaultValue(value));
        }
    }
    return item;
};

::PBench.Device.SetEntityValue <- function(owner, targetname, key, value, classname = "") {
    local item = ::PBench.Device.EnsureEntityState(owner, targetname, classname, "");
    if (item == null) {
        return false;
    }
    item.rawset(key, value);
    return true;
};

::PBench.Device.SetEntityValueByEnt <- function(owner, ent, key, value, classname = "") {
    local targetname = ::PBench.Device.GetEntityName(ent);
    if (classname == "") {
        classname = ::PBench.Device.GetEntityClassname(ent);
    }
    return ::PBench.Device.SetEntityValue(owner, targetname, key, value, classname);
};

::PBench.Device.GetEntityValue <- function(owner, targetname, key, fallback = null) {
    if (!("EntityStates" in owner)
        || targetname == null
        || targetname == ""
        || !(targetname in owner.EntityStates)
        || !(key in owner.EntityStates[targetname])) {
        return fallback;
    }
    return owner.EntityStates[targetname][key];
};

::PBench.Device.GetEntityValueByEnt <- function(owner, ent, key, fallback = null) {
    return ::PBench.Device.GetEntityValue(
        owner,
        ::PBench.Device.GetEntityName(ent),
        key,
        fallback);
};

::PBench.Device.EnsureTouchTables <- function(owner) {
    if (!("Touching" in owner)) owner.Touching <- {};
    if (!("PlayerTouching" in owner)) owner.PlayerTouching <- {};
    if (!("TouchPairs" in owner)) owner.TouchPairs <- {};
    if (!("TouchPairClasses" in owner)) owner.TouchPairClasses <- {};
};

::PBench.Device.RegisterCustomTrigger <- function(owner, id, classname) {
    ::PBench.Device.EnsureTouchTables(owner);
    owner.Touching.rawset(id, false);
    owner.PlayerTouching.rawset(id, false);
    if ("EnsureEntityState" in owner) {
        owner.EnsureEntityState(id, classname, "geometry");
    }
};

::PBench.Device.RefreshTouchState <- function(owner, id) {
    local prefix = id + ":";
    local touching = false;
    local playerTouching = false;
    local occupants = {};
    local touchingClasses = {};
    foreach (pairKey, active in owner.TouchPairs) {
        if (!active) {
            continue;
        }
        if (pairKey.len() < prefix.len()) {
            continue;
        }
        if (pairKey.slice(0, prefix.len()) != prefix) {
            continue;
        }
        touching = true;
        local targetname = pairKey.slice(prefix.len(), pairKey.len());
        if (pairKey in owner.TouchPairClasses
            && owner.TouchPairClasses[pairKey] == "player") {
            playerTouching = true;
        }
        if (pairKey in owner.TouchPairClasses) {
            local classname = owner.TouchPairClasses[pairKey];
            occupants.rawset(targetname, classname);
            touchingClasses.rawset(classname, true);
        }
    }
    owner.Touching.rawset(id, touching);
    owner.PlayerTouching.rawset(id, playerTouching);
    if ("SetEntityValue" in owner) {
        owner.SetEntityValue(id, "touching", touching, "");
        owner.SetEntityValue(id, "player_touching", playerTouching, "");
        owner.SetEntityValue(id, "occupants", occupants, "");
        owner.SetEntityValue(id, "touching_classes", touchingClasses, "");
    }
};

::PBench.Device.MarkCustomTouch <- function(owner, id, output, activatorEnt) {
    ::PBench.Device.EnsureTouchTables(owner);

    local activatorName = ::PBench.Device.GetEntityName(activatorEnt);
    local activatorClass = ::PBench.Device.GetEntityClassname(activatorEnt);
    local pairKey = id + ":" + activatorName;

    if (output == "OnStartTouch") {
        if (activatorName != "") {
            owner.TouchPairs.rawset(pairKey, true);
            owner.TouchPairClasses.rawset(pairKey, activatorClass);
        }
        ::PBench.Device.RefreshTouchState(owner, id);
        return true;
    }

    if (output == "OnEndTouch") {
        if (activatorName != "" && pairKey in owner.TouchPairs) {
            owner.TouchPairs.rawdelete(pairKey);
        }
        if (activatorName != "" && pairKey in owner.TouchPairClasses) {
            owner.TouchPairClasses.rawdelete(pairKey);
        }
        ::PBench.Device.RefreshTouchState(owner, id);
        return true;
    }

    return false;
};

::PBench.Device.IsCustomTriggerTouching <- function(owner, id) {
    return ("Touching" in owner) && (id in owner.Touching) && owner.Touching[id];
};

::PBench.Device.IsPlayerTouchingCustomTrigger <- function(owner, id) {
    return ("PlayerTouching" in owner)
        && (id in owner.PlayerTouching)
        && owner.PlayerTouching[id];
};

::PBench.Device.IsEntityTouchingCustomTrigger <- function(owner, id, targetname) {
    local pairKey = id + ":" + targetname;
    return ("TouchPairs" in owner) && pairKey in owner.TouchPairs;
};

::PBench.Device.IsClassTouchingCustomTrigger <- function(owner, id, classname) {
    if (!("TouchPairClasses" in owner)) {
        return false;
    }
    local prefix = id + ":";
    foreach (pairKey, pairClass in owner.TouchPairClasses) {
        if (pairClass != classname) {
            continue;
        }
        if (pairKey.len() >= prefix.len()
            && pairKey.slice(0, prefix.len()) == prefix) {
            return true;
        }
    }
    return false;
};

::PBench.Device.ResetEntityStates <- function() {
    foreach (classname, root in ::PBench.Device.ClassPredicateRoots) {
        if (root in ::PBench && "EntityStates" in ::PBench[root]) {
            ::PBench[root].EntityStates = {};
        }
        if (root in ::PBench && "Touching" in ::PBench[root]) {
            ::PBench[root].Touching = {};
        }
        if (root in ::PBench && "PlayerTouching" in ::PBench[root]) {
            ::PBench[root].PlayerTouching = {};
        }
        if (root in ::PBench && "TouchPairs" in ::PBench[root]) {
            ::PBench[root].TouchPairs = {};
        }
        if (root in ::PBench && "TouchPairClasses" in ::PBench[root]) {
            ::PBench[root].TouchPairClasses = {};
        }
    }
};

::PBench.Device.GetPredicateRootForClass <- function(classname) {
    if (classname in ::PBench.Device.ClassPredicateRoots) {
        return ::PBench.Device.ClassPredicateRoots[classname];
    }
    return "";
};

::PBench.Device.CallArgs <- function(fn, args) {
    local argc = (args == null) ? 0 : args.len();
    if (argc == 0) {
        return fn();
    }
    if (argc == 1) {
        return fn(args[0]);
    }
    if (argc == 2) {
        return fn(args[0], args[1]);
    }
    if (argc == 3) {
        return fn(args[0], args[1], args[2]);
    }
    printl("PBench device warning: too many predicate args.");
    return false;
};

::PBench.Device.CallPredicate <- function(root, methodName, args) {
    if (root == "") {
        return false;
    }

    if (!(root in ::PBench)
        || !("Predicate" in ::PBench[root])
        || !(methodName in ::PBench[root].Predicate)) {
        return false;
    }

    local method = ::PBench[root].Predicate[methodName];
    if (typeof method != "function") {
        return false;
    }

    if (methodName.len() >= 5 && methodName.slice(0, 5) == "Print") {
        return false;
    }

    try {
        return ::PBench.Device.CallArgs(method, args);
    }
    catch (e) {
        if ("Progress" in ::PBench && "Debug" in ::PBench.Progress
            && ::PBench.Progress.Debug) {
            printl("PBench device warning: predicate failed: " + e);
        }
    }
    return false;
};

printl("PBench device registry loaded.");
printl("********** PBench Device Registry **********");
