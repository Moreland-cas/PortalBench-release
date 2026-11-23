printl("********** PBench Label **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Label" in ::PBench)) {
    ::PBench.Label <- {};
}
else {
    ::PBench.Label = {};
}

::PBench.Label.Enabled <- false;
::PBench.Label.NameCount <- 0;
::PBench.Label.SeenDebugBboxesVisible <- false;
::PBench.Label.SeenDebugBboxes <- [];
::PBench.Label.SeenDebugBboxNames <- {};

::PBench.Label.SendConsoleCommand <- function(command) {
    if ("Utils" in ::PBench && "SendConsoleCommand" in ::PBench.Utils) {
        return ::PBench.Utils.SendConsoleCommand(command);
    }

    try {
        if ("SendToConsole" in getroottable()) {
            SendToConsole(command);
            return true;
        }
    }
    catch (e) {
        printl("PBench label warning: SendToConsole failed: " + e);
    }

    printl("PBench label warning: no console command API for: " + command);
    return false;
};

::PBench.Label.EnableConsole <- function() {
    ::PBench.Label.SendConsoleCommand("sv_cheats 1");
    ::PBench.Label.SendConsoleCommand("developer 1");
    ::PBench.Label.SendConsoleCommand("picker");
};

::PBench.Label.VectorStr <- function(vec) {
    if ("Entity" in ::PBench) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Label.SetTargetname <- function(ent, name) {
    if (ent == null) {
        return false;
    }
    if ("Utils" in ::PBench && "SetTargetname" in ::PBench.Utils) {
        ::PBench.Utils.SetTargetname(ent, name);
        return true;
    }
    try {
        ent.__KeyValueFromString("targetname", name);
        ent.__KeyValueFromString("Targetname", name);
        return true;
    }
    catch (e) {
        printl("PBench label warning: failed to set targetname: " + e);
    }
    return false;
};

::PBench.Label.GetEntityName <- function(ent) {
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

::PBench.Label.EnsureTargetname <- function(ent) {
    local oldName = ::PBench.Label.GetEntityName(ent);
    if (oldName != "") {
        return oldName;
    }

    ::PBench.Label.NameCount += 1;
    local name = "pbench_label_picker_" + ::PBench.Label.NameCount;
    ::PBench.Label.SetTargetname(ent, name);
    return name;
};

::PBench.Label.PrintEntityInfo <- function(ent) {
    if (!("Entity" in ::PBench) || !("ToJson" in ::PBench.Entity)) {
        printl("{\"hit\":false,\"error\":\"pbench/lib/source_entity is not loaded\"}");
        return false;
    }
    ::PBench.PrintEventJson(::PBench.Entity.ToJson(ent));
    return true;
};

::PBench.Label.ShowPickedEntity <- function(ent) {
    if (ent == null) {
        printl("PBench label warning: !picker did not resolve an entity.");
        return false;
    }

    ::PBench.Label.PrintEntityInfo(ent);
    return true;
};

::PBench.Label.ShowPickerInfo <- function() {
    return ::PBench.Label.SendConsoleCommand(
        "ent_fire !picker RunScriptCode "
        + "\"PBench.Label.ShowPickedEntity(self)\"");
};

::PBench.Label.DrawDebugBoxOverlay <- function(center, half, duration = 20.0) {
    if (center == null || half == null) {
        return false;
    }
    try {
        if ("DebugDrawBox" in getroottable()) {
            DebugDrawBox(
                center,
                Vector() - half,
                half,
                0,
                255,
                0,
                120,
                duration);
            return true;
        }
    }
    catch (e) {
    }
    return false;
};

::PBench.Label.ShowRayHitMarker <- function(point, edgeLength = 5.0) {
    if (point == null) {
        return false;
    }

    local half = edgeLength * 0.5;
    local extents = Vector(half, half, half);
    if (::PBench.Label.DrawDebugBoxOverlay(point, extents, 20.0)) {
        return true;
    }
    printl("PBench label warning: DebugDrawBox is not available for ray hit marker.");
    return false;
};

::PBench.Label.PrintViewRayHitPoint <- function(maxDistance = 8192.0) {
    if (!("Entity" in ::PBench) || !("VisibilityLoaded" in ::PBench)) {
        printl("PBench label warning: pbench/lib/source_entity and pbench/lib/visibility are not loaded.");
        return false;
    }

    local playerEnt = ::PBench.Player.Get();
    if (playerEnt == null) {
        printl("PBench label: view_ray_hit hit=false reason=no_player");
        return false;
    }

    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (eye == null || basis == null) {
        printl("PBench label: view_ray_hit hit=false reason=no_eye_or_view");
        return false;
    }

    local end = eye + basis.forward * maxDistance;
    local frac = TraceLine(eye, end, playerEnt);
    if (frac >= 1.0) {
        printl("PBench label: view_ray_hit hit=false"
            + " eye=" + ::PBench.Label.VectorStr(eye)
            + " end=" + ::PBench.Label.VectorStr(end)
            + " fraction=" + frac);
        return false;
    }

    local point = eye + (end - eye) * frac;
    printl("PBench label: view_ray_hit hit=true"
        + " point=" + ::PBench.Label.VectorStr(point));
    ::PBench.Label.ShowRayHitMarker(point, 5.0);
    return true;
};

::PBench.Label.VectorMin <- function(a, b) {
    return Vector(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z));
};

::PBench.Label.VectorMax <- function(a, b) {
    return Vector(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z));
};

::PBench.Label.ExpandMins <- function(vec, amount) {
    return Vector(vec.x - amount, vec.y - amount, vec.z - amount);
};

::PBench.Label.ExpandMaxs <- function(vec, amount) {
    return Vector(vec.x + amount, vec.y + amount, vec.z + amount);
};

::PBench.Label.DebugOrientedBox <- function(
    name,
    center,
    half,
    angles = null,
    showConsoleOverlay = true) {
    if (center == null || half == null) {
        printl("PBench label warning: DebugOrientedBox missing center/half.");
        return null;
    }
    if (!("Utils" in ::PBench) || !("CreateBBoxEntity" in ::PBench.Utils)) {
        printl("PBench label warning: bbox entity helper is not loaded.");
        return null;
    }

    local safeHalf = Vector(
        max(half.x, 1.0),
        max(half.y, 1.0),
        max(half.z, 1.0));
    if (angles == null) {
        angles = Vector();
    }

    local ent = ::PBench.Utils.CreateBBoxEntity(center, safeHalf, name, angles);
    if (ent == null) {
        printl("PBench label warning: failed to create debug bbox " + name);
        return null;
    }

    ::PBench.Label.SetTargetname(ent, name);
    try {
        ent.__KeyValueFromInt("StartDisabled", 0);
        ent.__KeyValueFromInt("spawnflags", 1);
        ent.__KeyValueFromInt("CollisionGroup", 1);
    }
    catch (e) {
    }

    if (showConsoleOverlay) {
        ::PBench.Label.SendConsoleCommand("ent_bbox " + name);
        ::PBench.Label.SendConsoleCommand("ent_text " + name);
    }
    return ent;
};

::PBench.Label.DebugBox <- function(name, mins, maxs, showConsoleOverlay = true) {
    if (mins == null || maxs == null) {
        printl("PBench label warning: DebugBox missing mins/maxs.");
        return null;
    }
    return ::PBench.Label.DebugOrientedBox(
        name,
        (mins + maxs) * 0.5,
        (maxs - mins) * 0.5,
        Vector(),
        showConsoleOverlay);
};

::PBench.Label.SanitizeDebugNamePart <- function(value) {
    local text = "" + value;
    local result = "";
    for (local i = 0; i < text.len(); i += 1) {
        local ch = text.slice(i, i + 1);
        if ((ch >= "a" && ch <= "z")
            || (ch >= "A" && ch <= "Z")
            || (ch >= "0" && ch <= "9")
            || ch == "_") {
            result += ch;
        }
        else {
            result += "_";
        }
    }
    if (result == "") {
        return "seen";
    }
    return result;
};

::PBench.Label.SeenVisibilityBboxName <- function(id, count) {
    local base = ::PBench.Label.SanitizeDebugNamePart(id);
    local name = base;
    if (!(name in ::PBench.Label.SeenDebugBboxNames)) {
        ::PBench.Label.SeenDebugBboxNames.rawset(name, true);
        return name;
    }
    name = base + "_" + count;
    ::PBench.Label.SeenDebugBboxNames.rawset(name, true);
    return name;
};

::PBench.Label.PointsAabb <- function(points, padding = 2.0) {
    if (points == null || points.len() == 0) {
        return null;
    }

    local mins = points[0];
    local maxs = points[0];
    foreach (point in points) {
        if (point == null) {
            continue;
        }
        mins = ::PBench.Label.VectorMin(mins, point);
        maxs = ::PBench.Label.VectorMax(maxs, point);
    }

    return {
        mins = ::PBench.Label.ExpandMins(mins, padding),
        maxs = ::PBench.Label.ExpandMaxs(maxs, padding)
    };
};

::PBench.Label.DebugPlane <- function(
    name,
    plane,
    padding = 2.0) {
    if (plane == null
        || typeof plane != "table"
        || !("origin" in plane)
        || !("size" in plane)
        || !("angles" in plane)) {
        printl("PBench label warning: DebugPlane missing oriented plane geometry.");
        return null;
    }
    local half = Vector(
        plane.size.x + padding,
        plane.size.y + padding,
        plane.size.z + padding);
    return ::PBench.Label.DebugOrientedBox(
        name,
        plane.origin,
        half,
        plane.angles);
};

::PBench.Label.DebugVolume <- function(
    name,
    corner,
    u_corner,
    v_corner,
    w_corner,
    padding = 2.0) {
    local u = u_corner - corner;
    local v = v_corner - corner;
    local w = w_corner - corner;
    local points = [
        corner,
        corner + u,
        corner + v,
        corner + w,
        corner + u + v,
        corner + u + w,
        corner + v + w,
        corner + u + v + w
    ];
    local aabb = ::PBench.Label.PointsAabb(points, padding);
    if (aabb == null) {
        return null;
    }
    return ::PBench.Label.DebugBox(name, aabb.mins, aabb.maxs);
};

::PBench.Label.GetSeenVisibilityPoints <- function(spec) {
    local points = [];
    if (spec == null || !("targetname" in spec)) {
        return points;
    }

    local classname = ("classname" in spec) ? spec.classname : "";
    if (classname == "pbench_plane"
        || classname == "pbench_volume") {
        if ("Seen" in ::PBench && "GetCustomGeometryPoints" in ::PBench.Seen) {
            return ::PBench.Seen.GetCustomGeometryPoints(spec);
        }
        return points;
    }

    local ent = null;
    if ("Seen" in ::PBench && "ResolveEntity" in ::PBench.Seen) {
        ent = ::PBench.Seen.ResolveEntity(spec);
    }
    else if ("ppmod" in getroottable() && "get" in ppmod) {
        try {
            ent = ppmod.get(spec.targetname);
        }
        catch (e) {
            ent = null;
        }
    }
    if (ent == null) {
        return points;
    }

    if ("Entity" in ::PBench && "GetVisibilitySamplePoints" in ::PBench.Entity) {
        return ::PBench.Entity.GetVisibilitySamplePoints(ent);
    }

    try {
        points.append(ent.GetOrigin());
    }
    catch (e2) {
    }
    return points;
};

::PBench.Label.ClearSeenVisibilityBboxes <- function() {
    foreach (ent in ::PBench.Label.SeenDebugBboxes) {
        try {
            if (ent != null && ent.IsValid()) {
                ent.Destroy();
            }
        }
        catch (e) {
        }
    }
    ::PBench.Label.SeenDebugBboxes = [];
    ::PBench.Label.SeenDebugBboxNames = {};
    ::PBench.Label.SeenDebugBboxesVisible = false;
    printl("PBench label: cleared seen visibility bboxes.");
    return true;
};

::PBench.Label.ShowSeenVisibilityBboxes <- function(padding = 2.0) {
    ::PBench.Label.ClearSeenVisibilityBboxes();
    local count = 0;
    local seenGeometryIds = {};
    if ("Seen" in ::PBench && "Entities" in ::PBench.Seen) {
        foreach (id, spec in ::PBench.Seen.Entities) {
            if ("classname" in spec
                && (spec.classname == "pbench_plane"
                    || spec.classname == "pbench_volume")) {
                // A custom geometry can be present in both `seen` and
                // `geometry`. Its seen bbox already visualizes the same
                // region, so remember it and skip the second geometry bbox.
                seenGeometryIds.rawset(id, true);
                if ("targetname" in spec) {
                    seenGeometryIds.rawset(spec.targetname, true);
                }
            }

            if ("classname" in spec
                && spec.classname == "pbench_plane"
                && "targetname" in spec
                && "Plane" in ::PBench
                && "Items" in ::PBench.Plane
                && spec.targetname in ::PBench.Plane.Items) {
                local name = ::PBench.Label.SeenVisibilityBboxName(id, count);
                local ent = ::PBench.Label.DebugPlane(
                    name,
                    ::PBench.Plane.Items[spec.targetname],
                    padding);
                if (ent != null) {
                    ::PBench.Label.SeenDebugBboxes.append(ent);
                    printl("PBench label: oriented plane bbox " + name + " id=" + id);
                    count += 1;
                }
                continue;
            }

            local points = ::PBench.Label.GetSeenVisibilityPoints(spec);
            local aabb = ::PBench.Label.PointsAabb(points, padding);
            if (aabb == null) {
                printl("PBench label warning: no visibility points for seen id=" + id);
                continue;
            }

            local name = ::PBench.Label.SeenVisibilityBboxName(id, count);
            local ent = ::PBench.Label.DebugBox(name, aabb.mins, aabb.maxs);
            if (ent != null) {
                ::PBench.Label.SeenDebugBboxes.append(ent);
                printl("PBench label: seen bbox " + name + " id=" + id);
                count += 1;
            }
        }
    }

    // Geometry is visualized independently of the YAML `seen` domain.  This
    // keeps V useful for inspecting every registered plane/volume, including
    // volumes which are intentionally excluded from `seen`.
    if ("Plane" in ::PBench && "Items" in ::PBench.Plane) {
        foreach (id, plane in ::PBench.Plane.Items) {
            if (id in seenGeometryIds) {
                continue;
            }
            local name = ::PBench.Label.SeenVisibilityBboxName("plane_" + id, count);
            local ent = ::PBench.Label.DebugPlane(
                name,
                plane,
                padding);
            if (ent != null) {
                ::PBench.Label.SeenDebugBboxes.append(ent);
                printl("PBench label: plane bbox " + name + " id=" + id);
                count += 1;
            }
        }
    }

    if ("Volume" in ::PBench && "Items" in ::PBench.Volume) {
        foreach (id, volume in ::PBench.Volume.Items) {
            if (id in seenGeometryIds) {
                continue;
            }
            local name = ::PBench.Label.SeenVisibilityBboxName("volume_" + id, count);
            local ent = ::PBench.Label.DebugVolume(
                name,
                volume.corner,
                volume.u_corner,
                volume.v_corner,
                volume.w_corner,
                padding);
            if (ent != null) {
                ::PBench.Label.SeenDebugBboxes.append(ent);
                printl("PBench label: volume bbox " + name + " id=" + id);
                count += 1;
            }
        }
    }

    ::PBench.Label.SeenDebugBboxesVisible = true;
    printl("PBench label: shown seen/geometry visibility bboxes count=" + count);
    return count > 0;
};

::PBench.Label.ToggleSeenVisibilityBboxes <- function() {
    if (::PBench.Label.SeenDebugBboxesVisible) {
        return ::PBench.Label.ClearSeenVisibilityBboxes();
    }
    return ::PBench.Label.ShowSeenVisibilityBboxes();
};

::PBench.Label.BindSeenVisibilityBboxToggle <- function() {
    ::PBench.Label.EnableConsole();
    ::PBench.Label.SendConsoleCommand(
        "bind v \"script PBench.Label.ToggleSeenVisibilityBboxes()\"");
    printl("PBench label: V toggles seen visibility bboxes.");
    return true;
};

::PBench.Label.BindKeys <- function() {
    ::PBench.Label.EnableConsole();
    ::PBench.Label.SendConsoleCommand(
        "bind f \"script PBench.Label.ShowPickerInfo()\"");
    ::PBench.Label.SendConsoleCommand(
        "bind q \"script PBench.Label.PrintViewRayHitPoint()\"");
    printl("PBench label: F shows picker entity info; Q prints view ray hit point.");
    return true;
};

::PBench.Label.Enable <- function(enable = true) {
    ::PBench.Label.Enabled = enable;
    if (enable) {
        ::PBench.Label.EnableConsole();
        return ::PBench.Label.BindKeys();
    }
    printl("PBench label: disabled.");
    return true;
};

::PBench.LabelLoaded <- true;

printl("PBench label loaded.");
printl("********** PBench Label **********");
