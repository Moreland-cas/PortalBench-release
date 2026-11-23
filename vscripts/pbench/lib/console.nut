printl("********** PBench Console Utils **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Utils" in ::PBench)) {
    ::PBench.Utils <- {};
}

::PBench.Utils.rawset("VectorStr", function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
});

::PBench.Utils.rawset("SetTargetname", function(ent, name) {
    if (ent == null) {
        return;
    }
    try {
        if ("ppmod" in getroottable() && "keyval" in ppmod) {
            ppmod.keyval(ent, "targetname", name);
            ppmod.keyval(ent, "Targetname", name);
            return;
        }
    }
    catch (e) {
    }
    ent.__KeyValueFromString("targetname", name);
    ent.__KeyValueFromString("Targetname", name);
});

::PBench.Utils.rawset("SendConsoleCommand", function(command) {
    try {
        if ("SendToConsole" in getroottable()) {
            SendToConsole(command);
            return true;
        }
    }
    catch (e) {
        printl("PBench console warning: SendToConsole failed: " + e);
    }
    return false;
});

::PBench.Utils.rawset("CreateBBoxEntity", function(origin, size, name, angles = null) {
    if ("ppmod" in getroottable() && "trigger" in ppmod) {
        if (angles == null) {
            angles = Vector();
        }
        return ppmod.trigger(origin, size, "trigger_multiple", angles);
    }

    local ent = Entities.CreateByClassname("trigger_multiple");
    if (ent == null) {
        return null;
    }
    ent.__KeyValueFromInt("Solid", 3);
    ent.__KeyValueFromInt("CollisionGroup", 21);
    ent.__KeyValueFromInt("SpawnFlags", 1);
    ent.SetAbsOrigin(origin);
    if (angles != null) {
        ent.SetAngles(angles.x, angles.y, angles.z);
    }
    ent.SetSize(Vector() - size, size);
    EntFireByHandle(ent, "Enable", "", 0.0, null, null);
    return ent;
});

::PBench.rawset("ConsoleUtilsLoaded", true);

printl("PBench console utils loaded.");
printl("********** PBench Console Utils **********");
