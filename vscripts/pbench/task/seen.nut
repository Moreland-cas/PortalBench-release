printl("********** PBench Seen **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Seen" in ::PBench)) {
    ::PBench.Seen <- {};
}
else {
    ::PBench.Seen = {};
}

::PBench.Seen.DebugEvents <- false;
IncludeScript("pbench/lib/surface_visibility");
::PBench.Seen.AllowPortalVisibility <- false;
::PBench.Seen.Entities <- {};
::PBench.Seen.Done <- {};
::PBench.Seen.Predicate <- {};
::PBench.Seen.Gate <- null;
::PBench.Seen.GateOpened <- false;

::PBench.Seen.Now <- function() {
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.Seen.Reset <- function() {
    ::PBench.Seen.Entities = {};
    ::PBench.Seen.Done = {};
    ::PBench.Seen.Gate = null;
    ::PBench.Seen.GateOpened = false;
};

::PBench.Seen.SetGate <- function(gateSpec) {
    if (gateSpec == null) {
        ::PBench.Seen.Gate = null;
        return true;
    }
    if (typeof gateSpec != "table"
        || !("door" in gateSpec)
        || gateSpec.door == null
        || gateSpec.door == "") {
        printl("PBench seen warning: invalid seen_gate spec.");
        return false;
    }

    local predicate = "IsFullyOpen";
    if ("predicate" in gateSpec && gateSpec.predicate != null) {
        predicate = "" + gateSpec.predicate;
    }

    if (predicate != "IsFullyOpen") {
        printl("PBench seen warning: unsupported seen_gate predicate: "
            + predicate);
        return false;
    }

    ::PBench.Seen.Gate = {
        door = "" + gateSpec.door,
        predicate = predicate
    };
    return true;
};

::PBench.Seen.IsGateOpen <- function() {
    if (::PBench.Seen.Gate == null) {
        return true;
    }
    if (::PBench.Seen.GateOpened) {
        return true;
    }
    if (!("Door" in ::PBench)
        || !("Predicate" in ::PBench.Door)
        || !("IsFullyOpen" in ::PBench.Door.Predicate)) {
        return false;
    }

    local predicate = "IsFullyOpen";
    if ("predicate" in ::PBench.Seen.Gate) {
        predicate = ::PBench.Seen.Gate.predicate;
    }
    if (predicate == "IsFullyOpen") {
        if (::PBench.Door.Predicate.IsFullyOpen(::PBench.Seen.Gate.door)) {
            ::PBench.Seen.GateOpened = true;
            return true;
        }
        return false;
    }
    return false;
};

::PBench.Seen.RegisterEntity <- function(id, targetname, classname = "", entityIndex = null) {
    local spec = {
        id = id,
        targetname = targetname,
        classname = classname,
        kind = (classname == "pbench_plane" || classname == "pbench_volume")
            ? "geometry"
            : "entity"
    };
    if (entityIndex != null) {
        spec.entity_index <- entityIndex;
    }
    ::PBench.Seen.Entities.rawset(id, spec);
    ::PBench.Seen.Done.rawset(id, false);
};

::PBench.Seen.PrintEvent <- function(id) {
    local targetname = id;
    if (id in ::PBench.Seen.Entities
        && "targetname" in ::PBench.Seen.Entities[id]) {
        targetname = ::PBench.Seen.Entities[id].targetname;
    }

    ::PBench.PrintEvent(
        "seen",
        "\"seen_entity\":" + ::PBench.Json.String(targetname),
        ::PBench.Seen.Now());
};

::PBench.Seen.Mark <- function(id) {
    local first = !(id in ::PBench.Seen.Done) || !::PBench.Seen.Done[id];
    ::PBench.Seen.Done.rawset(id, true);
    if (!first) {
        return false;
    }
    ::PBench.Seen.PrintEvent(id);
    if (::PBench.Seen.DebugEvents) {
        printl("PBench seen debug: id=" + id
            + " time=" + ::PBench.Seen.Now());
    }
    return first;
};

::PBench.Seen.Predicate.IsSeen <- function(targetname) {
    local spec = ::PBench.Seen.FindSpec(targetname);
    local id = spec != null && "id" in spec ? spec.id : targetname;
    return id in ::PBench.Seen.Done && ::PBench.Seen.Done[id];
};

::PBench.Seen.ResolveEntity <- function(spec) {
    if (spec == null || spec.kind == "geometry") return null;
    return ::PBench.MapEntity.Resolve(spec.targetname);
};

// Spec active_when gates hide deactivated objects from the seen scan exactly
// like segmentation; every failure mode keeps the object scannable.
::PBench.Seen.SpecActive <- function(spec) {
    if (!("Gating" in ::PBench) || !("IsActive" in ::PBench.Gating)) {
        return true;
    }
    if (spec == null || !("targetname" in spec)) return true;
    return ::PBench.Gating.IsActive(spec.targetname);
};

::PBench.Seen.BoolJson <- function(value) {
    return value ? "true" : "false";
};

::PBench.Seen.FindSpec <- function(ref) {
    local key = "" + ref;
    if (key in ::PBench.Seen.Entities) {
        return ::PBench.Seen.Entities[key];
    }
    foreach (id, spec in ::PBench.Seen.Entities) {
        if (id == key) {
            return spec;
        }
        if ("targetname" in spec && spec.targetname == key) {
            return spec;
        }
    }
    return null;
};

// Restore run-level knowledge without replaying events or entity handlers.
::PBench.Seen.RestoreDone <- function(targetname) {
    local spec = ::PBench.Seen.FindSpec(targetname);
    if (spec == null) throw "cannot restore unregistered seen entity: " + targetname;
    ::PBench.Seen.Done.rawset(spec.id, true);
};

// Match perception's (classname, targetname) hazard grouping. Merge corrected
// world corners, never raw engine bounds; leave other entity geometry alone.
::PBench.Seen.GetBoundingBoxCorners <- function(ent) {
    local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
    local classname = ::PBench.Entity.GetClassname(ent);
    local name = ::PBench.Entity.GetName(ent);
    if ((classname != "trigger_portal_cleanser" && classname != "trigger_hurt")
        || name == "") return corners;

    local points = [];
    local member = null;
    local count = 0;
    while ((member = ::Entities.FindByName(member, name)) != null) {
        // FindByName supports patterns; only exact names belong to this group.
        if (::PBench.Entity.GetName(member) != name
            || ::PBench.Entity.GetClassname(member) != classname) continue;
        count += 1;
        foreach (point in ::PBench.Entity.GetWorldBoundingBoxCorners(member))
            points.append(point);
    }
    if (count < 2 || points.len() == 0) return corners;
    local low = Vector(points[0].x, points[0].y, points[0].z);
    local high = Vector(low.x, low.y, low.z);
    foreach (point in points) {
        if (point.x < low.x) low.x = point.x;
        if (point.y < low.y) low.y = point.y;
        if (point.z < low.z) low.z = point.z;
        if (point.x > high.x) high.x = point.x;
        if (point.y > high.y) high.y = point.y;
        if (point.z > high.z) high.z = point.z;
    }
    local merged = [];
    foreach (x in [low.x, high.x])
        foreach (y in [low.y, high.y])
            foreach (z in [low.z, high.z])
                merged.append(Vector(x, y, z));
    return merged;
};

::PBench.Seen.SpecVisibility <- function(spec, visibilityContext = null, portalContext = null) {
    local ent = ::PBench.Seen.ResolveEntity(spec);
    local visible = false;
    local error = "";

    try {
        if (visibilityContext == null) {
            visibilityContext = ::PBench.Entity.BuildVisibilityContext();
            if (::PBench.Seen.AllowPortalVisibility)
                portalContext = ::PBench.Entity.BuildTrackedPortalContext();
        }
        if (ent != null) {
            local corners = ::PBench.Seen.GetBoundingBoxCorners(ent);
            visible = ::PBench.SurfaceVisibility.IsVisible(
                ::PBench.SurfaceVisibility.BoxFaces(corners),
                visibilityContext);
            if (!visible && ::PBench.Seen.AllowPortalVisibility && portalContext != null) {
                local classname = ::PBench.Entity.GetClassname(ent);
                local points = ::PBench.Entity.GetVisibilitySamplePoints(ent);
                if (classname == "trigger_portal_cleanser" || classname == "trigger_hurt") {
                    points = corners.slice(0);
                    if (corners.len() == 8) points.append((corners[0] + corners[7]) * 0.5);
                }
                foreach (point in points) {
                    if (::PBench.Entity.IsPointVisibleThroughPortalWithContext(
                        point, visibilityContext, portalContext)) { visible=true; break; }
                }
            }
        }
        else {
            visible = ::PBench.Seen.IsCustomGeometryVisible(
                spec,
                visibilityContext,
                portalContext);
        }
    }
    catch (e) {
        error = "" + e;
    }

    return {
        ent = ent,
        visible = visible,
        error = error
    };
};

::PBench.Seen.DebugOne <- function(ref) {
    local spec = ::PBench.Seen.FindSpec(ref);
    local gateOpen = ::PBench.Seen.IsGateOpen();

    local json = "{";
    json += "\"type\":\"seen_one_debug\"";
    json += ",\"time\":" + ::PBench.Seen.Now();
    json += ",\"ref\":" + ::PBench.Json.String("" + ref);
    json += ",\"registered\":" + ::PBench.Seen.BoolJson(spec != null);
    json += ",\"gate_open\":" + ::PBench.Seen.BoolJson(gateOpen);

    if (spec != null) {
        local id = ("id" in spec) ? spec.id : "" + ref;
        local done = id in ::PBench.Seen.Done && ::PBench.Seen.Done[id];
        local customGeometry = false;
        if ("classname" in spec
            && (spec.classname == "pbench_plane"
                || spec.classname == "pbench_volume")) {
            customGeometry = true;
        }

        local result = {
            ent = null,
            visible = false,
            error = ""
        };
        if ("Entity" in ::PBench) {
            result = ::PBench.Seen.SpecVisibility(spec);
        }

        json += ",\"id\":" + ::PBench.Json.String(id);
        json += ",\"targetname\":" + ::PBench.Json.String(spec.targetname);
        json += ",\"classname\":" + ::PBench.Json.String(
            ("classname" in spec) ? spec.classname : "");
        json += ",\"done\":" + ::PBench.Seen.BoolJson(done);
        json += ",\"found\":" + ::PBench.Seen.BoolJson(result.ent != null);
        local record = ::PBench.MapEntity.GetRecord(spec.targetname);
        json += ",\"resolve_status\":" + ::PBench.Json.String(
            record != null ? record.resolve_status : "not_registered");
        json += ",\"candidate_count\":"
            + (record != null ? record.candidate_count : 0);
        json += ",\"resolve_attempts\":" + (record != null ? record.resolve_attempts : 0);
        if ("entity_index" in spec) {
            json += ",\"configured_entity_index\":" + spec.entity_index;
        }
        json += ",\"custom_geometry\":" + ::PBench.Seen.BoolJson(customGeometry);
        json += ",\"visible\":" + ::PBench.Seen.BoolJson(result.visible);
        json += ",\"spec_active\":" + ::PBench.Seen.BoolJson(
            ::PBench.Seen.SpecActive(spec));
        json += ",\"would_tick_seen\":"
            + ::PBench.Seen.BoolJson(
                gateOpen && !done && result.visible
                && ::PBench.Seen.SpecActive(spec));
        if (result.ent != null && "Entity" in ::PBench) {
            json += ",\"entity\":"
                + ::PBench.Entity.ToCompactJson(result.ent);
        }
        if (result.error != "") {
            json += ",\"error\":" + ::PBench.Json.String(result.error);
        }
        else if (record != null && record.resolve_error != "") {
            json += ",\"error\":" + ::PBench.Json.String(record.resolve_error);
        }
    }

    json += "}";
    ::PBench.PrintEventJson(json);
};

::PBench.Seen.DebugStatus <- function() {
    local playerEnt = null;
    local eye = null;
    local basis = null;
    if ("PlayerView" in ::PBench) {
        try {
            playerEnt = ::PBench.Player.Get();
        }
        catch (e) {
        }
        try {
            eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
        }
        catch (e2) {
        }
        try {
            basis = ::PBench.PlayerView.GetBasis(playerEnt);
        }
        catch (e3) {
        }
    }

    local json = "{";
    json += "\"type\":\"seen_debug\"";
    json += ",\"time\":" + ::PBench.Seen.Now();
    json += ",\"count\":" + ::PBench.Seen.Entities.len();
    json += ",\"player_found\":" + ::PBench.Seen.BoolJson(playerEnt != null);
    json += ",\"eye_found\":" + ::PBench.Seen.BoolJson(eye != null);
    json += ",\"basis_found\":" + ::PBench.Seen.BoolJson(basis != null);
    json += ",\"items\":[";

    local firstItem = true;
    foreach (id, spec in ::PBench.Seen.Entities) {
        if (!firstItem) {
            json += ",";
        }
        firstItem = false;

        local done = id in ::PBench.Seen.Done && ::PBench.Seen.Done[id];
        local result = {
            ent = null,
            visible = false,
            error = ""
        };
        if ("Entity" in ::PBench) {
            result = ::PBench.Seen.SpecVisibility(spec);
        }

        json += "{";
        json += "\"id\":" + ::PBench.Json.String(id);
        json += ",\"targetname\":" + ::PBench.Json.String(spec.targetname);
        json += ",\"classname\":" + ::PBench.Json.String(
            ("classname" in spec) ? spec.classname : "");
        json += ",\"done\":" + ::PBench.Seen.BoolJson(done);
        json += ",\"found\":" + ::PBench.Seen.BoolJson(result.ent != null);
        json += ",\"visible\":" + ::PBench.Seen.BoolJson(result.visible);
        if (result.ent != null && "Entity" in ::PBench) {
            json += ",\"entity\":" + ::PBench.Entity.ToCompactJson(result.ent);
        }
        if (result.error != "") {
            json += ",\"error\":" + ::PBench.Json.String(result.error);
        }
        json += "}";
    }

    json += "]}";
    ::PBench.PrintEventJson(json);
};

::PBench.Seen.DebugClass <- function(classname, limit = 32) {
    local json = "{";
    json += "\"type\":\"seen_class_debug\"";
    json += ",\"time\":" + ::PBench.Seen.Now();
    json += ",\"classname\":" + ::PBench.Json.String(classname);
    json += ",\"items\":[";

    local ent = null;
    local count = 0;
    while ((ent = ::Entities.FindByClassname(ent, classname)) != null) {
        if (count >= limit) {
            break;
        }
        if (count > 0) {
            json += ",";
        }
        if ("Entity" in ::PBench) {
            json += ::PBench.Entity.ToCompactJson(ent);
        }
        else {
            json += "{\"hit\":true}";
        }
        count += 1;
    }

    json += "]";
    json += ",\"count\":" + count;
    json += "}";
    ::PBench.PrintEventJson(json);
};

::PBench.Seen.GetHandler <- function(classname) {
    if (classname == "prop_weighted_cube"
        && "Cube" in ::PBench
        && "OnSeen" in ::PBench.Cube) {
        return ::PBench.Cube.OnSeen;
    }
    if (classname == "pbench_plane"
        && "Plane" in ::PBench
        && "OnSeen" in ::PBench.Plane) {
        return ::PBench.Plane.OnSeen;
    }
    if (classname == "pbench_volume"
        && "Volume" in ::PBench
        && "OnSeen" in ::PBench.Volume) {
        return ::PBench.Volume.OnSeen;
    }
    if ("Entity" in ::PBench && "OnSeen" in ::PBench.Entity) {
        return ::PBench.Entity.OnSeen;
    }
    return null;
};

::PBench.Seen.Dispatch <- function(spec, ent) {
    local handler = ::PBench.Seen.GetHandler(
        ("classname" in spec) ? spec.classname : "");
    local first = false;
    if (handler == null) {
        first = ::PBench.Seen.Mark(spec.id);
    }
    else {
        first = handler(spec.id, ent, spec);
    }

    if (first
        && ::PBench.Seen.DebugEvents
        && "MapLoader" in ::PBench
        && "ShowEntityDebug" in ::PBench.MapLoader
        && "targetname" in spec) {
        ::PBench.MapLoader.ShowEntityDebug(spec.targetname);
    }

    return first;
};

::PBench.Seen.GetCustomGeometryPoints <- function(spec) {
    local points = [];
    if (spec == null || !("targetname" in spec) || !("classname" in spec)) {
        return points;
    }

    local targetname = spec.targetname;
    local classname = spec.classname;
    if (classname == "pbench_plane"
        && "Plane" in ::PBench
        && "VisibilityPoints" in ::PBench.Plane) {
        return ::PBench.Plane.VisibilityPoints(targetname);
    }
    if (classname == "pbench_volume"
        && "Volume" in ::PBench
        && "VisibilityPoints" in ::PBench.Volume) {
        return ::PBench.Volume.VisibilityPoints(targetname);
    }
    return points;
};

::PBench.Seen.IsCustomGeometryVisible <- function(
    spec,
    visibilityContext = null,
    portalContext = null) {
    local points = ::PBench.Seen.GetCustomGeometryPoints(spec);
    if (visibilityContext == null) {
        visibilityContext = ::PBench.Entity.BuildVisibilityContext();
        if (::PBench.Seen.AllowPortalVisibility)
            portalContext = ::PBench.Entity.BuildTrackedPortalContext();
    }
    local faces = [];
    if (points.len() == 4) faces = [[points[0],points[1],points[3],points[2]]];
    else if (points.len() == 8) {
        // Volume.VisibilityPoints uses a different corner order from entity OBBs.
        faces = ::PBench.SurfaceVisibility.BoxFaces(
            [points[0],points[3],points[2],points[6],points[1],points[5],points[4],points[7]]);
    }
    if (::PBench.SurfaceVisibility.IsVisible(faces, visibilityContext)) return true;
    if (::PBench.Seen.AllowPortalVisibility && portalContext != null) {
        foreach (point in points) {
            if (::PBench.Entity.IsPointVisibleThroughPortalWithContext(
                point, visibilityContext, portalContext)) return true;
        }
    }
    return false;
};

// The entity scan is pulled by the host at observation time so seen state is
// derived from the exact pose each delivered frame captures. While the game
// runs, only the gate latch is maintained: the world cannot change while
// paused, so periodic latch sampling only misses a door transition shorter
// than one tick.
::PBench.Seen.TickGate <- function() {
    return ::PBench.Seen.IsGateOpen();
};

::PBench.Seen.Tick <- function() {
    if (!("Entity" in ::PBench)) {
        return;
    }
    if (!::PBench.Seen.IsGateOpen()) {
        return;
    }

    local visibilityContext = ::PBench.Entity.BuildVisibilityContext();
    if (visibilityContext == null) {
        return;
    }
    local portalContext = ::PBench.Seen.AllowPortalVisibility
        ? ::PBench.Entity.BuildTrackedPortalContext() : null;

    foreach (id, spec in ::PBench.Seen.Entities) {
        if (id in ::PBench.Seen.Done && ::PBench.Seen.Done[id]) {
            continue;
        }
        if (!::PBench.Seen.SpecActive(spec)) {
            continue;
        }
        local result = null;
        try {
            result = ::PBench.Seen.SpecVisibility(
                spec,
                visibilityContext,
                portalContext);
        }
        catch (e) {
            if (::PBench.Seen.DebugEvents) {
                printl("PBench seen warning: visibility failed"
                    + " id=" + id
                    + " targetname=" + spec.targetname
                    + " error=" + e);
            }
            continue;
        }
        if (result != null && result.visible) {
            ::PBench.Seen.Dispatch(spec, result.ent);
        }
    }
};

printl("PBench seen loaded.");
printl("********** PBench Seen **********");
