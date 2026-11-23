printl("********** PBench Portal Debug **********");

if (!("PBench" in getroottable()) || !("Portal" in ::PBench)) {
    printl("PBench portal debug warning: load pbench/device/portal first.");
}
else {
if (!("Predicate" in ::PBench.Portal)) {
    ::PBench.Portal.Predicate <- {};
}
else {
    ::PBench.Portal.Predicate = {};
}

if (!("Editor" in ::PBench.Portal)) {
    ::PBench.Portal.Editor <- {};
}
else {
    ::PBench.Portal.Editor = {};
}

::PBench.Portal.Debug <- {};
::PBench.Portal.Debug.RegionDetectors <- {};

if (!("GetEntityOrigin" in ::PBench.Portal)) {
    ::PBench.Portal.GetEntityOrigin <- function(ent) {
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
}

if (!("GetEntityAngles" in ::PBench.Portal)) {
    ::PBench.Portal.GetEntityAngles <- function(ent) {
        if (ent == null) {
            return null;
        }
        if ("Entity" in ::PBench) {
            return ::PBench.Entity.GetAngles(ent);
        }
        try {
            return ent.GetAngles();
        }
        catch (e) {
            return null;
        }
    };
}

if (!("VectorStr" in ::PBench.Portal)) {
    ::PBench.Portal.VectorStr <- function(vec) {
        if ("Entity" in ::PBench) {
            return ::PBench.Entity.VectorStr(vec);
        }
        if (vec == null) {
            return "null";
        }
        return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
    };
}

::PBench.Portal.Editor.Entity <- null;
::PBench.Portal.Editor.Portal <- null;
::PBench.Portal.Editor.BaseName <- "pbench_portal_bbox_editor";
::PBench.Portal.Editor.Name <- "pbench_portal_bbox_editor";
::PBench.Portal.Editor.Count <- 0;
::PBench.Portal.Editor.NormalHalfSize <- 10.0;
::PBench.Portal.Editor.RightHalfSize <- 32.0;
::PBench.Portal.Editor.UpHalfSize <- 56.0;
::PBench.Portal.Editor.Step <- 5.0;

::PBench.Portal.CreateRegionDetector <- function(origin, size, targetname = "") {
    local detector = Entities.CreateByClassname("func_portal_detector");
    if (detector == null) {
        return null;
    }

    detector.__KeyValueFromInt("Solid", 3);
    detector.__KeyValueFromInt("CollisionGroup", 10);
    detector.__KeyValueFromInt("CheckAllIDs", 1);
    if (targetname != "") {
        detector.__KeyValueFromString("Targetname", targetname);
    }
    detector.SetAbsOrigin(origin);
    detector.SetSize(Vector() - size, size);
    EntFireByHandle(detector, "Enable", "", 0.0, null, null);
    return detector;
};

::PBench.Portal.Editor.IsEnabled <- function() {
    return true;
};

::PBench.Portal.Editor.KillCurrent <- function() {
    if (::PBench.Portal.Editor.Entity != null) {
        try {
            if (::PBench.Portal.Editor.Entity.IsValid()) {
                EntFireByHandle(
                    ::PBench.Portal.Editor.Entity,
                    "Kill",
                    "",
                    0.0,
                    null,
                    null);
            }
        }
        catch (e) {
        }
    }
    local old = null;
    while ((old = Entities.FindByName(old, ::PBench.Portal.Editor.Name)) != null) {
        try {
            EntFireByHandle(old, "Kill", "", 0.0, null, null);
        }
        catch (e2) {
        }
    }
    ::PBench.Portal.Editor.Entity = null;
};

::PBench.Portal.Editor.ApplySize <- function() {
    local ent = ::PBench.Portal.Editor.Entity;
    if (ent == null) {
        return false;
    }
    try {
        if (!ent.IsValid()) {
            ::PBench.Portal.Editor.Entity = null;
            printl("PBench portal bbox editor warning: editor bbox is invalid.");
            return false;
        }
    }
    catch (e) {
        ::PBench.Portal.Editor.Entity = null;
        printl("PBench portal bbox editor warning: editor bbox is invalid: " + e);
        return false;
    }

    local normal = ::PBench.Portal.Editor.NormalHalfSize;
    local right = ::PBench.Portal.Editor.RightHalfSize;
    local up = ::PBench.Portal.Editor.UpHalfSize;

    try {
        ent.SetSize(Vector(-normal, -right, -up), Vector(normal, right, up));
    }
    catch (e) {
        printl("PBench portal bbox editor warning: SetSize failed: " + e);
        return false;
    }
    return true;
};

::PBench.Portal.Editor.ShowBBox <- function() {
    if ("Utils" in ::PBench && "SendConsoleCommand" in ::PBench.Utils) {
        ::PBench.Utils.SendConsoleCommand("sv_cheats 1");
        ::PBench.Utils.SendConsoleCommand("developer 1");
        ::PBench.Utils.SendConsoleCommand("ent_bbox "
            + ::PBench.Portal.Editor.Name);
        return;
    }
    if ("SendToConsole" in getroottable()) {
        SendToConsole("sv_cheats 1");
        SendToConsole("developer 1");
        SendToConsole("ent_bbox " + ::PBench.Portal.Editor.Name);
    }
};

::PBench.Portal.Editor.PrintState <- function(label = "state") {
    local ent = ::PBench.Portal.Editor.Entity;
    local origin = null;
    local angles = null;
    if (ent != null) {
        origin = ::PBench.Portal.GetEntityOrigin(ent);
        angles = ::PBench.Portal.GetEntityAngles(ent);
    }
    if (origin == null) {
        origin = Vector();
    }
    if (angles == null) {
        angles = Vector();
    }

    printl("PBench debug: portal bbox editor " + label
        + " name=" + ::PBench.Portal.Editor.Name
        + " origin=" + ::PBench.Portal.VectorStr(origin)
        + " angles=" + ::PBench.Portal.VectorStr(angles)
        + " normal_half_size="
        + ::PBench.Portal.Editor.NormalHalfSize
        + " right_half_size="
        + ::PBench.Portal.Editor.RightHalfSize
        + " up_half_size="
        + ::PBench.Portal.Editor.UpHalfSize);
};

::PBench.Portal.Editor.CreateForPortal <- function(portal) {
    if (portal == null) {
        return null;
    }

    ::PBench.Portal.Editor.KillCurrent();
    ::PBench.Portal.Editor.Portal = portal;
    ::PBench.Portal.Editor.Count += 1;
    ::PBench.Portal.Editor.Name = ::PBench.Portal.Editor.BaseName
        + "_" + ::PBench.Portal.Editor.Count;
    ::PBench.Portal.Editor.NormalHalfSize = 10.0;
    ::PBench.Portal.Editor.RightHalfSize = 32.0;
    ::PBench.Portal.Editor.UpHalfSize = 56.0;

    local ent = Entities.CreateByClassname("trigger_multiple");
    if (ent == null) {
        printl("PBench portal bbox editor error: failed to create trigger_multiple.");
        return null;
    }

    ent.__KeyValueFromString("targetname", ::PBench.Portal.Editor.Name);
    ent.__KeyValueFromString("Targetname", ::PBench.Portal.Editor.Name);
    ent.__KeyValueFromInt("Solid", 3);
    ent.__KeyValueFromInt("CollisionGroup", 21);
    ent.__KeyValueFromInt("SpawnFlags", 1);
    ent.SetAbsOrigin(::PBench.Portal.GetEntityOrigin(portal));
    try {
        ent.SetForwardVector(portal.GetForwardVector());
    }
    catch (e) {
        try {
            local angles = portal.GetAngles();
            ent.SetAngles(angles.x, angles.y, angles.z);
        }
        catch (e2) {
        }
    }

    ::PBench.Portal.Editor.Entity = ent;
    ::PBench.Portal.Editor.ApplySize();
    EntFireByHandle(ent, "Enable", "", 0.0, null, null);

    ::PBench.Portal.Editor.ShowBBox();
    ::PBench.Portal.Editor.PrintState("created");
    return ent;
};

::PBench.Portal.Editor.Resize <- function(rightDelta, upDelta) {
    if (::PBench.Portal.Editor.Entity == null) {
        printl("PBench portal bbox editor warning: no active editor bbox.");
        return false;
    }

    local minSize = 1.0;
    ::PBench.Portal.Editor.RightHalfSize += rightDelta;
    ::PBench.Portal.Editor.UpHalfSize += upDelta;
    if (::PBench.Portal.Editor.RightHalfSize < minSize) {
        ::PBench.Portal.Editor.RightHalfSize = minSize;
    }
    if (::PBench.Portal.Editor.UpHalfSize < minSize) {
        ::PBench.Portal.Editor.UpHalfSize = minSize;
    }

    if (!::PBench.Portal.Editor.ApplySize()) {
        return false;
    }
    ::PBench.Portal.Editor.PrintState("resized");
    return true;
};

::PBench.Portal.Editor.GrowUp <- function() {
    return ::PBench.Portal.Editor.Resize(
        0.0,
        ::PBench.Portal.Editor.Step);
};

::PBench.Portal.Editor.ShrinkUp <- function() {
    return ::PBench.Portal.Editor.Resize(
        0.0,
        0.0 - ::PBench.Portal.Editor.Step);
};

::PBench.Portal.Editor.GrowRight <- function() {
    return ::PBench.Portal.Editor.Resize(
        ::PBench.Portal.Editor.Step,
        0.0);
};

::PBench.Portal.Editor.ShrinkRight <- function() {
    return ::PBench.Portal.Editor.Resize(
        0.0 - ::PBench.Portal.Editor.Step,
        0.0);
};

::PBench.Portal.Output.OnRegionDetectorTouch <- function(
    detector,
    portal,
    eventName) {
    return true;
};

::PBench.Portal.ConnectPersistentRegionDetector <- function(detector) {
    detector.__KeyValueFromString(
        "OnStartTouchPortal",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnRegionDetectorTouch(self, activator, \"portal\")\x001B0\x001B-1");
    detector.__KeyValueFromString(
        "OnStartTouchPortal1",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnRegionDetectorTouch(self, activator, \"portal1\")\x001B0\x001B-1");
    detector.__KeyValueFromString(
        "OnStartTouchPortal2",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnRegionDetectorTouch(self, activator, \"portal2\")\x001B0\x001B-1");
    detector.__KeyValueFromString(
        "OnStartTouchLinkedPortal",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnRegionDetectorTouch(self, activator, \"linked_portal\")\x001B0\x001B-1");
};

::PBench.Portal.CreatePersistentRegionDetector <- function(
    origin,
    size,
    targetname = "pbench_portal_region_detector") {
    local detector = ::PBench.Portal.CreateRegionDetector(
        origin,
        size,
        targetname);
    if (detector == null) {
        printl("PBench portal warning: failed to create persistent region detector.");
        return null;
    }

    ::PBench.Portal.ConnectPersistentRegionDetector(detector);
    ::PBench.Portal.Debug.RegionDetectors.rawset(targetname, detector);
    printl("PBench portal region detector created: name=" + targetname
        + " entity_index=" + ::PBench.Portal.GetEntityIndex(detector)
        + " origin=" + ::PBench.Portal.VectorStr(origin)
        + " size=" + ::PBench.Portal.VectorStr(size));
    return detector;
};

::PBench.Portal.Predicate.IsActive <- function(portal, callback = null) {
    local pp = ::PBench.Portal.GetPPModPortal(portal);
    if (pp == null || !("GetActivatedState" in pp)) {
        if (callback != null) {
            callback(false);
        }
        return null;
    }

    local promise = pp.GetActivatedState();
    if (callback != null) {
        promise.then(function(state):(callback) {
            callback(state);
        });
    }
    return promise;
};

::PBench.Portal.Predicate.GetPartner <- function(portal, callback = null) {
    local pp = ::PBench.Portal.GetPPModPortal(portal);
    if (pp == null || !("GetPartnerInstance" in pp)) {
        if (callback != null) {
            callback(null);
        }
        return null;
    }

    local promise = pp.GetPartnerInstance();
    if (callback != null) {
        promise.then(function(partner):(callback) {
            callback(partner);
        });
    }
    return promise;
};

::PBench.Portal.Predicate.HasPortalInRegion <- function(
    origin,
    size,
    callback = null) {
    if (!("ppromise" in getroottable())) {
        printl("PBench portal warning: pbench/third_party/ppmod ppromise is not loaded.");
        if (callback != null) {
            callback(false);
        }
        return null;
    }
    if (!("ppmod" in getroottable()) || !("scrq_add" in ppmod)) {
        printl("PBench portal warning: pbench/third_party/ppmod script queue is not loaded.");
        if (callback != null) {
            callback(false);
        }
        return null;
    }

    return ppromise(function(resolve, reject):(origin, size, callback) {
        local detector = ::PBench.Portal.CreateRegionDetector(
            origin,
            size,
            "pbench_portal_region_detector");
        if (detector == null) {
            if (callback != null) {
                callback(false);
            }
            resolve(false);
            return;
        }

        local scrq_idx = ppmod.scrq_add(function(hit):(resolve, callback) {
            if (callback != null) {
                callback(hit);
            }
            resolve(hit);
        }, 1);

        detector.__KeyValueFromString(
            "OnStartTouchPortal",
            "!self\x001BRunScriptCode\x001Bppmod.scrq_get("
                + scrq_idx
                + ")(true);self.Destroy()\x001B0\x001B1");
        detector.__KeyValueFromString(
            "OnUser1",
            "!self\x001BRunScriptCode\x001Bif(self.IsValid())ppmod.scrq_get("
                + scrq_idx
                + ")(false)\x001B0\x001B1");
        detector.__KeyValueFromString(
            "OnUser1",
            "!self\x001BKill\x1B\x001B0\x001B1");
        EntFireByHandle(detector, "FireUser1", "", 0.0, null, null);
    });
};

::PBench.Portal.Predicate.OnPlane <- function(planeName) {
    return "Plane" in ::PBench
        && "Predicate" in ::PBench.Plane
        && ::PBench.Plane.Predicate.HasPortalOn(planeName);
};

::PBench.Portal.Predicate.PrintBoolPredicate <- function(
    predicateName,
    result,
    portal) {
    local extra = "\"result\":" + ::PBench.Portal.BoolJson(result);
    extra += ",\"portal_entity\":"
        + ::PBench.Portal.EntityToJson(portal);
    extra += ",\"predicate_name\":" + ::PBench.Portal.Str(predicateName);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Portal.Predicate.PrintEntityPredicate <- function(
    predicateName,
    ent,
    portal) {
    local extra = "\"result_entity\":" + ::PBench.Portal.EntityToJson(ent);
    extra += ",\"portal_entity\":"
        + ::PBench.Portal.EntityToJson(portal);
    extra += ",\"predicate_name\":" + ::PBench.Portal.Str(predicateName);
    ::PBench.PrintEvent("predicate", extra);
};

::PBench.Portal.Predicate.PrintIsActive <- function(portal) {
    ::PBench.Portal.Predicate.IsActive(portal, function(state):(portal) {
        ::PBench.Portal.Predicate.PrintBoolPredicate(
            "PrintIsActive",
            state,
            portal);
    });
};

::PBench.Portal.Predicate.PrintGetPartner <- function(portal) {
    ::PBench.Portal.Predicate.GetPartner(portal, function(partner):(portal) {
        ::PBench.Portal.Predicate.PrintEntityPredicate(
            "PrintGetPartner",
            partner,
            portal);
    });
};

::PBench.Portal.Predicate.PrintHasPortalInRegion <- function(origin, size) {
    ::PBench.Portal.Predicate.HasPortalInRegion(
        origin,
        size,
        function(hit):(origin, size) {
            local extra = "\"result\":" + ::PBench.Portal.BoolJson(hit);
            extra += ",\"origin\":" + ::PBench.Portal.VectorStr(origin);
            extra += ",\"size\":" + ::PBench.Portal.VectorStr(size);
            extra += ",\"predicate_name\":"
                + ::PBench.Portal.Str("PrintHasPortalInRegion");
            ::PBench.PrintEvent("predicate", extra);
        });
};

::PBench.Portal.PrintPortals <- function() {
    local count = 0;
    local portal = null;

    while ((portal = Entities.FindByClassname(
        portal,
        ::PBench.Portal.Classname)) != null) {
            printl("PBench portal: present entity_index="
                + ::PBench.Portal.GetEntityIndex(portal)
                + " classname=" + ::PBench.Portal.GetEntityClassname(portal)
                + " origin="
                + ::PBench.Portal.VectorStr(
                    ::PBench.Portal.GetEntityOrigin(portal)));
        count += 1;
    }

    printl("PBench portal: count = " + count);
};

::PBench.Portal.Help <- function() {
    printl("PBench portal debug loaded.");
    printl("Try:");
    printl("script PBench.Portal.PrintPortals()");
    printl("script PBench.Portal.Predicate.PrintIsActive(portal)");
    printl("script PBench.Portal.Predicate.PrintGetPartner(portal)");
    printl("script PBench.Portal.Predicate.PrintHasPortalInRegion(origin, size)");
};

::PBench.Portal.Help();
}

printl("********** PBench Portal Debug **********");
