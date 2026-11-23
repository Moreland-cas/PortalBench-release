printl("********** PBench Control API **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("ApiControl" in ::PBench)) {
    ::PBench.ApiControl <- {};
}
else {
    ::PBench.ApiControl = {};
}

// Keep the controller-facing color query independent of pbench/device/portal.
IncludeScript("pbench/control/segmentation");

// The latter may have been loaded by an older live game session, whereas this
// API script is re-executed whenever PortalApiController is constructed.
::PBench.ApiControl.BluePortalModelName <- "models/portals/portal1.mdl";
::PBench.ApiControl.OrangePortalModelName <- "models/portals/portal2.mdl";
::PBench.ApiControl.PortalClassname <- "prop_portal";

::PBench.ApiControl.PoseJson <- function() {
    local playerEnt = null;
    local origin = null;
    local angles = null;
    local eyePos = null;
    local eyeAngles = null;
    local eyes = null;
    local basis = null;
    local viewReady = false;
    local velocity = null;

    try {
        if ("Player" in ::PBench && "Get" in ::PBench.Player) {
            playerEnt = ::PBench.Player.Get();
        }
    }
    catch (e) {
        playerEnt = null;
    }

    if (playerEnt != null) {
        try {
            velocity = playerEnt.GetVelocity();
        }
        catch (velocityError) {
            velocity = null;
        }
        try {
            origin = playerEnt.GetOrigin();
        }
        catch (e2) {
            origin = null;
        }
        try {
            angles = playerEnt.GetAngles();
        }
        catch (e3) {
            angles = null;
        }
        try {
            eyePos = playerEnt.EyePosition();
        }
        catch (e4) {
            eyePos = origin;
        }
        if (eyePos == null) {
            eyePos = origin;
        }
        try {
            local view = ::PBench.PlayerView.GetSnapshot(playerEnt);
            if (view != null) {
                eyes = view.eyes;
                eyeAngles = view.angles;
                viewReady = true;
            }
        }
        catch (e5) {
            eyeAngles = null;
        }
        try {
            // Reuse the validated tracker for the whole pose snapshot.
            if (eyes != null) {
                basis = ::PBench.PlayerView.BasisFromEyes(eyes);
                viewReady = true;
            }
        }
        catch (e6) {
            basis = null;
        }
    }

    local json = "{";
    json += "\"ok\":" + (playerEnt != null ? "true" : "false");
    json += ",\"origin\":" + ::PBench.Json.Vector(origin);
    json += ",\"angles\":" + ::PBench.Json.Vector(angles);
    json += ",\"eye_position\":" + ::PBench.Json.Vector(eyePos);
    json += ",\"eye_angles\":" + ::PBench.Json.Vector(eyeAngles);
    json += ",\"velocity\":" + ::PBench.Json.Vector(velocity);
    if (basis != null) {
        json += ",\"forward\":" + ::PBench.Json.Vector(basis.forward);
        json += ",\"right\":" + ::PBench.Json.Vector(basis.right);
        json += ",\"up\":" + ::PBench.Json.Vector(basis.up);
    }
    else {
        json += ",\"forward\":null,\"right\":null,\"up\":null";
    }
    json += ",\"view_ready\":" + (viewReady ? "true" : "false");
    json += "}";
    return json;
};

::PBench.ApiControl.PrintPose <- function() {
    printl(::PBench.ApiControl.PoseJson());
};

// Movement-blocking ray trace. A plain TraceLine passes through light
// bridges and glass/grate barrier panes, yet the walking player is stopped
// by all of them, so movement targets must come from a trace that treats
// them as solid. This is the movement counterpart of the visibility traces,
// which deliberately pass through glass, grates, and portals.

// Entry fraction of the segment eye->end into the box at center whose three
// half-extent vectors span an orthogonal frame. The slab test runs in the
// box's own frame, so it is exact both for world-axis bridge boxes and for
// the merged barrier rectangles. Returns 1.0 unless the segment enters the
// box from outside the box.
::PBench.ApiControl.SegmentBoxEntryFraction <- function(
    eye,
    end,
    center,
    axisU,
    axisV,
    axisT,
    includeInside = false) {
    local delta = end - eye;
    local tEnter = 0.0;
    local tExit = 1.0;
    foreach (axis in [axisU, axisV, axisT]) {
        local half = ::PBench.Entity.VectorLength(axis);
        if (half <= 0.001) {
            continue;
        }
        local n = axis * (1.0 / half);
        local d = n.Dot(delta);
        local o = n.Dot(eye - center);
        if (d > -0.000001 && d < 0.000001) {
            if (o < -half || o > half) {
                return 1.0;
            }
            continue;
        }
        local t1 = (-half - o) / d;
        local t2 = (half - o) / d;
        if (t1 > t2) {
            local swap = t1;
            t1 = t2;
            t2 = swap;
        }
        if (t1 > tEnter) tEnter = t1;
        if (t2 < tExit) tExit = t2;
        if (tEnter > tExit) {
            return 1.0;
        }
    }
    // An eye already inside a box (standing on a light bridge, say) is not a
    // forward entry; keep the plain TraceLine result instead.
    if (tEnter <= 0.001) {
        return includeInside && tExit > 0.0 ? 0.0 : 1.0;
    }
    return tEnter;
};

// Blockers are collected per call because light bridges appear and vanish
// with their emitters; the glass/grate rectangles are the cached merged
// panes from ::PBench.Barrier.EnsureRects.
::PBench.ApiControl.CollectMovementBlockers <- function() {
    local blockers = [];

    // Light bridge bboxes are world-axis offsets from their origin (see
    // GetWorldBoundingBoxCorners), so the world unit axes are the box frame.
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "projected_wall_entity")) != null) {
        local origin = ::PBench.Entity.GetOrigin(ent);
        local mins = ::PBench.Entity.GetBoundingMins(ent);
        local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
        if (origin == null || mins == null || maxs == null) {
            continue;
        }
        local center = origin + (mins + maxs) * 0.5;
        blockers.append({
            center = center,
            axisU = Vector((maxs.x - mins.x) * 0.5, 0.0, 0.0),
            axisV = Vector(0.0, (maxs.y - mins.y) * 0.5, 0.0),
            axisT = Vector(0.0, 0.0, (maxs.z - mins.z) * 0.5)
        });
    }

    // Skip the barrier rectangles when an older live session has not loaded
    // map/barrier.nut yet.
    if ("Barrier" in ::PBench) {
        foreach (rect in ::PBench.Barrier.EnsureRects()) {
            blockers.append({
                center = rect.center,
                axisU = rect.uHalf,
                axisV = rect.vHalf,
                axisT = rect.tHalf
            });
        }
    }
    // Doors bound a local navigation segment even while open: the airlock
    // can join two distant world-space regions. Use the refined oriented box.
    ent = null;
    while ((ent = Entities.FindByClassname(ent, "prop_testchamber_door")) != null) {
        local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
        if (corners.len() != 8) continue;
        blockers.append({
            center = (corners[0] + corners[7]) * 0.5,
            axisU = (corners[4] - corners[0]) * 0.5,
            axisV = (corners[2] - corners[0]) * 0.5,
            axisT = (corners[1] - corners[0]) * 0.5,
            door = ent
        });
    }
    return blockers;
};

// The movement counterpart of TraceLine: the nearest surface the walking
// player can actually reach, with light bridges and glass/grate barriers
// treated as solid. Callers tracing a batch from one view pass the blockers
// in; a single trace collects them itself.
::PBench.ApiControl.MovementTraceFraction <- function(
    eye,
    end,
    playerEnt,
    blockers = null) {
    return ::PBench.ApiControl.MovementTrace(eye, end, playerEnt, blockers).fraction;
};

::PBench.ApiControl.MovementTrace <- function(eye, end, playerEnt, blockers = null) {
    local fraction = TraceLine(eye, end, playerEnt);
    local door = null;
    if (blockers == null) {
        blockers = ::PBench.ApiControl.CollectMovementBlockers();
    }
    foreach (blocker in blockers) {
        local entry = ::PBench.ApiControl.SegmentBoxEntryFraction(
            eye,
            end,
            blocker.center,
            blocker.axisU,
            blocker.axisV,
            blocker.axisT,
            "door" in blocker);
        // Include ties: an engine door hit must retain its door identity.
        if (entry < 1.0 && entry <= fraction + 0.000001) {
            fraction = entry;
            door = "door" in blocker ? blocker.door : null;
        }
    }
    return { fraction = fraction, door = door };
};

::PBench.ApiControl.ImagePointTraceJson <- function(
    u,
    v,
    maxDistance = 8192.0,
    fovDegrees = ::PBench.Entity.actual_hfov,
    aspectRatio = ::PBench.Entity.AspectRatio, movementBlocking = true) {
    // Image coordinates use the usual convention: (0, 0) is top-left and
    // (1, 1) is bottom-right.  They must refer to the unmodified game image,
    // not a resized/cropped view supplied to an agent.
    if (u < 0.0 || u > 1.0 || v < 0.0 || v > 1.0) {
        return "{\"hit\":false,\"reason\":\"image coordinates must be in [0, 1]\"}";
    }
    if (maxDistance <= 0.0 || fovDegrees <= 0.0 || aspectRatio <= 0.0) {
        return "{\"hit\":false,\"reason\":\"invalid trace parameters\"}";
    }

    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (playerEnt == null || eye == null || basis == null) {
        return "{\"hit\":false,\"reason\":\"player view unavailable\"}";
    }

    // This is the inverse of PBench.Entity.IsPointInPlayerFrustum's
    // perspective projection.  The basis's `right` direction is deliberately
    // used here so both projection and unprojection share the same convention.
    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    local halfVerticalTan = halfHorizontalTan / aspectRatio;
    local cameraX = (u * 2.0 - 1.0) * halfHorizontalTan;
    local cameraY = (1.0 - v * 2.0) * halfVerticalTan;
    local rayDirection = basis.forward + basis.right * cameraX + basis.up * cameraY;
    local end = eye + rayDirection * maxDistance;
    // Aiming uses the engine's first scene hit. Walking additionally clamps
    // against authored movement blockers. Neither mode traverses portals.
    local trace = movementBlocking
        ? ::PBench.ApiControl.MovementTrace(eye, end, playerEnt)
        : { fraction = TraceLine(eye, end, playerEnt), door = null };
    local fraction = trace.fraction;

    if (fraction >= 1.0) {
        return "{\"hit\":false,\"reason\":\"ray did not hit within max distance\"}";
    }

    local hitPos = eye + (end - eye) * fraction;
    local json = "{\"hit\":true";
    json += ",\"image_xy\":[" + u + "," + v + "]";
    json += ",\"origin\":" + ::PBench.Json.Vector(eye);
    json += ",\"direction\":" + ::PBench.Json.Vector(rayDirection);
    json += ",\"fraction\":" + fraction;
    json += ",\"hit_pos\":" + ::PBench.Json.Vector(hitPos);
    if (trace.door != null) {
        json += ",\"door\":{\"targetname\":"
            + ::PBench.Json.String(::PBench.Entity.GetName(trace.door));
        json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(trace.door) + "}";
    }
    json += "}";
    return json;
};


::PBench.ApiControl.ResolveEntity <- function(targetName, entityIndex) {
    local hasTargetName = typeof targetName == "string" && targetName.len() > 0;
    local hasEntityIndex = entityIndex != null && entityIndex >= 0;
    if (!hasTargetName && !hasEntityIndex) {
        return null;
    }

    // A non-empty target name deliberately takes precedence over entity_index.
    // This lets callers use a stable map name while still passing through an
    // optional observation entity_index.
    if (hasTargetName) {
        return Entities.FindByName(null, targetName);
    }

    local entity = null;
    while ((entity = Entities.Next(entity)) != null) {
        if (::PBench.Entity.GetIndex(entity) == entityIndex) {
            return entity;
        }
    }
    return null;
};

// Door instances on the two sides of a world portal can share a targetname.
// A traced/observed index binds the exact instance; never fall back to its twin.
::PBench.ApiControl.ResolveDoor <- function(targetName, entityIndex) {
    local hasIndex = entityIndex != null && entityIndex >= 0;
    local entity = ::PBench.ApiControl.ResolveEntity(hasIndex ? null : targetName, entityIndex);
    if (entity == null || ::PBench.Entity.GetClassname(entity) != "prop_testchamber_door") return null;
    if (hasIndex && typeof targetName == "string" && targetName.len() > 0
        && ::PBench.Entity.GetName(entity) != targetName) return null;
    return entity;
};

// pbench_plane / pbench_volume are VScript-side geometry with no engine
// entity behind their names, so a named center query must consult their
// registration tables before the engine entity list.
::PBench.ApiControl.GeometryCenter <- function(targetName) {
    if (typeof targetName != "string" || targetName.len() == 0) {
        return null;
    }
    if ("Plane" in ::PBench && targetName in ::PBench.Plane.Items) {
        return ::PBench.Plane.Items[targetName].origin;
    }
    if ("Volume" in ::PBench && targetName in ::PBench.Volume.Items) {
        local volume = ::PBench.Volume.Items[targetName];
        return volume.corner + (volume.a + volume.b + volume.c) * 0.5;
    }
    return null;
};

::PBench.ApiControl.GetEntityCenterJson <- function(targetName, entityIndex) {
    local geometryCenter = ::PBench.ApiControl.GeometryCenter(targetName);
    if (geometryCenter != null) {
        // Synthetic geometry has no engine index; -1 keeps the field numeric
        // while the targetname identity check stays authoritative.
        local json = "{\"hit\":true";
        json += ",\"targetname\":" + ::PBench.Json.String(targetName);
        json += ",\"entity_index\":-1";
        json += ",\"center\":" + ::PBench.Json.Vector(geometryCenter);
        json += "}";
        return json;
    }

    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid entity identity\"}";
    }

    local origin = ::PBench.Entity.GetOrigin(entity);
    local mins = ::PBench.Entity.GetBoundingMins(entity);
    local maxs = ::PBench.Entity.GetBoundingMaxs(entity);
    if (origin == null || mins == null || maxs == null) {
        return "{\"hit\":false,\"reason\":\"entity bbox unavailable\"}";
    }

    local center = origin + (mins + maxs) * 0.5;
    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    json += ",\"center\":" + ::PBench.Json.Vector(center);
    json += "}";
    return json;
};

::PBench.ApiControl.GetEntityClassnameJson <- function(targetName, entityIndex) {
    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid entity identity\"}";
    }

    local classname = ::PBench.Entity.GetClassname(entity);
    if (classname == null || classname.len() == 0) {
        return "{\"hit\":false,\"reason\":\"entity classname unavailable\"}";
    }

    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    json += ",\"classname\":" + ::PBench.Json.String(classname);
    json += "}";
    return json;
};

::PBench.ApiControl.GetEntityWorldBBoxJson <- function(targetName, entityIndex) {
    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid entity identity\"}";
    }

    // Reuse the exact oriented world-space bbox used by instance visibility
    // and instance-segmentation projection.  Unlike origin + mins/maxs, these
    // corners include the entity's local-basis rotation.
    local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(entity);
    if (corners.len() != 8) {
        return "{\"hit\":false,\"reason\":\"world bbox unavailable\"}";
    }

    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    json += ",\"corners\":[";
    for (local i = 0; i < corners.len(); i += 1) {
        if (i > 0) {
            json += ",";
        }
        json += ::PBench.Json.Vector(corners[i]);
    }
    json += "]}";
    return json;
};

::PBench.ApiControl.PickupCubeEntityJson <- function(targetName, entityIndex) {
    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid pickup entity identity\"}";
    }

    local classname = ::PBench.Entity.GetClassname(entity);
    if (classname != "prop_weighted_cube" && classname != "prop_monster_box") {
        return "{\"hit\":false,\"reason\":\"target is not a pickup cube\"}";
    }
    return ::PBench.Entity.ToJson(entity);
};

::PBench.ApiControl.PickupTurretEntityJson <- function(targetName, entityIndex) {
    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid pickup entity identity\"}";
    }

    if (::PBench.Entity.GetClassname(entity) != "npc_portal_turret_floor") {
        return "{\"hit\":false,\"reason\":\"target is not a floor turret\"}";
    }
    return ::PBench.Entity.ToJson(entity);
};

// What the player currently holds, from the agent-perspective aggregation
// over the carryable device states. hit:false means the hands are empty.
::PBench.ApiControl.HeldEntityJson <- function() {
    local held = null;
    if ("Player" in ::PBench && "GetHeldEntity" in ::PBench.Player) {
        held = ::PBench.Player.GetHeldEntity();
    }
    if (held == null) {
        return "{\"hit\":false,\"reason\":\"nothing is held\"}";
    }

    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(held));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(held);
    json += ",\"classname\":"
        + ::PBench.Json.String(::PBench.Entity.GetClassname(held));
    json += "}";
    return json;
};

// The player_passed flag is Door device state (event-driven, set when the
// player crosses the door). The registry and door scripts load lazily for
// controller contexts that never ran the full bootstrap.
::PBench.ApiControl.DoorPlayerPassedJson <- function(targetName, entityIndex) {
    if (!("Door" in ::PBench)) {
        if ("DoIncludeScript" in getroottable()) {
            DoIncludeScript("pbench/device/registry", getroottable());
            DoIncludeScript("pbench/device/door", getroottable());
        }
        else if ("IncludeScript" in getroottable()) {
            IncludeScript("pbench/device/registry");
            IncludeScript("pbench/device/door");
        }
    }

    local entity = ::PBench.ApiControl.ResolveDoor(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid door identity\"}";
    }
    if (::PBench.Entity.GetClassname(entity) != "prop_testchamber_door") {
        return "{\"hit\":false,\"reason\":\"entity is not a test-chamber door\"}";
    }

    local passed = false;
    if ("Door" in ::PBench && "Device" in ::PBench) {
        passed = ::PBench.Door.Predicate.HasPlayerPassed(entity);
    }

    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    json += ",\"player_passed\":" + (passed ? "true" : "false");
    json += "}";
    return json;
};

// Live state and geometry for the core door movement helper.
::PBench.ApiControl.DoorNavigationJson <- function(targetName, entityIndex) {
    if (!("Door" in ::PBench)) {
        ::PBench.ApiControl.DoorPlayerPassedJson(targetName, entityIndex);
    }
    local entity = ::PBench.ApiControl.ResolveDoor(targetName, entityIndex);
    if (entity == null || ::PBench.Entity.GetClassname(entity) != "prop_testchamber_door") {
        return "{\"hit\":false,\"reason\":\"test-chamber door unavailable\"}";
    }
    local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(entity);
    if (corners.len() != 8 || !("Door" in ::PBench)) {
        return "{\"hit\":false,\"reason\":\"door state or geometry unavailable\"}";
    }
    local json = "{\"hit\":true,\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    // Registry categories describe storage (entity/geometry), not public
    // semantics. Older specs auto-register this native airlock with an empty
    // category. Both world-portal twins use this exact authored targetname.
    local category = ::PBench.MapEntity.GetCategory(::PBench.Entity.GetName(entity));
    if (::PBench.Entity.GetName(entity) == "@entrance_airlock_door") {
        category = "pre_entrance_door";
    }
    json += ",\"category\":" + ::PBench.Json.String(category);
    local fullyOpen = ::PBench.Door.Predicate.IsFullyOpen(entity)
        && !::PBench.Door.Predicate.IsOpening(entity)
        && !::PBench.Door.Predicate.IsClosing(entity);
    json += ",\"fully_open\":" + (fullyOpen ? "true" : "false");
    json += ",\"state_known\":" + (::PBench.Door.IsStateKnown(entity) ? "true" : "false");
    json += ",\"player_passed\":"
        + (::PBench.Door.Predicate.HasPlayerPassed(entity) ? "true" : "false");
    json += ",\"corners\":[";
    for (local i = 0; i < corners.len(); i++) {
        if (i > 0) json += ",";
        json += ::PBench.Json.Vector(corners[i]);
    }
    return json + "]}";
};

::PBench.ApiControl.PortalByColorJson <- function(colorName) {
    if (!("Portal" in ::PBench)
        || !("State" in ::PBench.Portal)) {
        return "{\"hit\":false,\"reason\":\"portal tracking unavailable\"}";
    }

    local color = null;
    if (colorName == "blue") {
        color = 1;
    }
    else if (colorName == "orange") {
        color = 2;
    }
    else {
        return "{\"hit\":false,\"reason\":\"unknown portal color\"}";
    }

    if (!("by_color" in ::PBench.Portal.State)
        || !(color in ::PBench.Portal.State.by_color)) {
        return "{\"hit\":false,\"reason\":\"portal not found\"}";
    }

    local portalInfo = ::PBench.Portal.State.by_color[color];
    if (portalInfo.presence == false) {
        return "{\"hit\":false,\"reason\":\"portal not found\"}";
    }
    local portal = portalInfo.ent;
    local origin = ::PBench.Portal.GetEntityOrigin(portal);
    local forward = null;
    try {
        forward = portal.GetForwardVector();
    }
    catch (e) {
        forward = null;
    }
    if (origin == null || forward == null) {
        return "{\"hit\":false,\"reason\":\"portal transform unavailable\"}";
    }

    local json = "{\"hit\":true";
    json += ",\"portal_color\":" + ::PBench.Json.String(colorName);
    json += ",\"entity_index\":" + portalInfo.entity_index;
    json += ",\"origin\":" + ::PBench.Json.Vector(origin);
    json += ",\"forward\":" + ::PBench.Json.Vector(forward);
    json += "}";
    return json;
};

// Asynchronously print whether one colored portal belongs to a currently
// linked, traversable pair.  This intentionally borrows ppmod's
// func_portal_detector technique without constructing a persistent
// ppmod.portal instance or its trigger_multiple.
::PBench.ApiControl.RunPortalDetectorProbe <- function(origin, outputName, marker, token) {
    // One micro detector at the given origin: the requested output races an
    // immediately-fired FireUser1, whichever fires first prints the
    // tokenized result and destroys the detector (the loser no-ops on
    // IsValid), so both branches self-clean and the answer arrives within
    // one tick. The game must be simulating for the touch outputs to fire.
    local detector = Entities.CreateByClassname("func_portal_detector");
    if (detector == null) {
        printl(marker + token + ":unknown");
        return;
    }

    detector.__KeyValueFromInt("Solid", 3);
    detector.__KeyValueFromInt("CollisionGroup", 10);
    detector.SetAbsOrigin(origin);
    detector.SetSize(Vector(-0.1, -0.1, -0.1), Vector(0.1, 0.1, 0.1));
    detector.__KeyValueFromInt("CheckAllIDs", 1);
    EntFireByHandle(detector, "Enable", "", 0.0, null, null);

    local trueOutput = "!self\x001BRunScriptCode\x001B"
        + "if(self.IsValid()){"
        + "EntFireByHandle(self,\"Disable\",\"\",0.0,null,null);"
        + "printl(\"" + marker + token + ":true\");"
        + "self.Destroy()}"
        + "\x001B0\x001B1";
    local falseOutput = "!self\x001BRunScriptCode\x001B"
        + "if(self.IsValid()){"
        + "EntFireByHandle(self,\"Disable\",\"\",0.0,null,null);"
        + "printl(\"" + marker + token + ":false\");"
        + "self.Destroy()}"
        + "\x001B0\x001B1";

    detector.__KeyValueFromString(outputName, trueOutput);
    detector.__KeyValueFromString("OnUser1", falseOutput);
    EntFireByHandle(detector, "FireUser1", "", 0.0, null, null);
};

// Shared prechecks for the portal probes: resolve the requested color's
// claimed origin from the placement-fed State. Prints false without a
// detector when there is nothing to probe.
::PBench.ApiControl.PortalProbeOrigin <- function(colorName, marker, token) {
    local color = null;
    if (colorName == "blue") {
        color = 1;
    }
    else if (colorName == "orange") {
        color = 2;
    }
    else {
        printl(marker + token + ":false");
        return null;
    }

    if (!("Portal" in ::PBench)
        || !("State" in ::PBench.Portal)) {
        printl(marker + token + ":false");
        return null;
    }

    if (!("by_color" in ::PBench.Portal.State)
        || !(color in ::PBench.Portal.State.by_color)) {
        printl(marker + token + ":false");
        return null;
    }

    local portalInfo = ::PBench.Portal.State.by_color[color];
    if (portalInfo.presence == false) {
        printl(marker + token + ":false");
        return null;
    }
    local portal = portalInfo.ent;
    local origin = ::PBench.Portal.GetEntityOrigin(portal);
    if (portal == null
        || origin == null
        || (origin.x == 0 && origin.y == 0 && origin.z == 0)) {
        printl(marker + token + ":false");
        return null;
    }
    return origin;
};

::PBench.ApiControl.ProbePortalTraversable <- function(colorName, token) {
    local marker = "__PBENCH_PORTAL_TRAVERSABLE__";
    if (typeof token != "string") {
        return;
    }
    local origin = ::PBench.ApiControl.PortalProbeOrigin(colorName, marker, token);
    if (origin == null) {
        return;
    }
    ::PBench.ApiControl.RunPortalDetectorProbe(
        origin, "OnStartTouchLinkedPortal", marker, token);
};

// Origin-based diagnostic variants bypass State prechecks. Raw detector touch
// is geometric evidence only and may remain true after a native fizzle.
::PBench.ApiControl.ProbePortalTraversableAt <- function(x, y, z, token) {
    local marker = "__PBENCH_PORTAL_TRAVERSABLE__";
    if (typeof token != "string") {
        return;
    }
    ::PBench.ApiControl.RunPortalDetectorProbe(
        Vector(x, y, z), "OnStartTouchLinkedPortal", marker, token);
};

// OnStartTouchPortal reports detector contact, not rendering. Live tests show
// that a fizzler-cleared hidden remnant can still produce true. Use the portal
// snapshot's lifecycle-aware presence for observation, never raw touch alone.
::PBench.ApiControl.ProbePortalTouch <- function(colorName, token) {
    local marker = "__PBENCH_PORTAL_TOUCH__";
    if (typeof token != "string") {
        return;
    }
    local origin = ::PBench.ApiControl.PortalProbeOrigin(colorName, marker, token);
    if (origin == null) {
        return;
    }
    ::PBench.ApiControl.RunPortalDetectorProbe(
        origin, "OnStartTouchPortal", marker, token);
};

::PBench.ApiControl.ProbePortalTouchAt <- function(x, y, z, token) {
    local marker = "__PBENCH_PORTAL_TOUCH__";
    if (typeof token != "string") {
        return;
    }
    ::PBench.ApiControl.RunPortalDetectorProbe(
        Vector(x, y, z), "OnStartTouchPortal", marker, token);
};

// Live diagnostic scan of candidates, independent of the snapshot. Fizzled
// remnants can retain a usable origin; this scan does not establish presence.
::PBench.ApiControl.PortalScanJson <- function() {
    local json = "{\"portals\":[";
    local first = true;
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, ::PBench.Portal.Classname)) != null) {
        local origin = ::PBench.Portal.GetEntityOrigin(ent);
        if (!::PBench.Portal.IsUsableOrigin(origin)) {
            continue;
        }
        local colorName = ::PBench.Portal.ColorNameForEntity(
            ent, ::PBench.Portal.GetEntityIndex(ent));
        if (colorName == null) {
            continue;
        }
        if (!first) {
            json += ",";
        }
        first = false;
        json += "{\"portal_color\":" + ::PBench.Json.String(colorName)
            + ",\"entity_index\":" + ::PBench.Portal.GetEntityIndex(ent)
            + ",\"origin\":" + ::PBench.Portal.VectorJson(origin) + "}";
    }
    json += "]}";
    return json;
};

::PBench.ApiControl.PortalColorForEntityJson <- function(targetName, entityIndex) {
    local entity = ::PBench.ApiControl.ResolveEntity(targetName, entityIndex);
    if (entity == null) {
        return "{\"hit\":false,\"reason\":\"invalid portal identity\"}";
    }

    local modelName = ::PBench.Entity.GetModelName(entity);
    if (::PBench.Entity.GetClassname(entity) != ::PBench.ApiControl.PortalClassname) {
        local notPortalJson = "{\"hit\":false";
        notPortalJson += ",\"reason\":\"entity is not a prop_portal\"";
        notPortalJson += ",\"targetname\":"
            + ::PBench.Json.String(::PBench.Entity.GetName(entity));
        notPortalJson += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
        notPortalJson += ",\"model\":" + ::PBench.Json.String(modelName);
        notPortalJson += "}";
        return notPortalJson;
    }

    local colorName = null;
    if (modelName == ::PBench.ApiControl.BluePortalModelName) {
        colorName = "blue";
    }
    else if (modelName == ::PBench.ApiControl.OrangePortalModelName) {
        colorName = "orange";
    }
    if (colorName == null) {
        return "{\"hit\":false,\"reason\":\"unknown portal model\""
            + ",\"model\":" + ::PBench.Json.String(modelName) + "}";
    }

    local json = "{\"hit\":true";
    json += ",\"targetname\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(entity));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(entity);
    json += ",\"portal_color\":" + ::PBench.Json.String(colorName);
    json += ",\"model\":" + ::PBench.Json.String(modelName);
    json += "}";
    return json;
};

// Twelve edges for the corner order emitted by GetWorldBoundingBoxCorners:
// x outer, y middle, z inner.  The response intentionally contains segments,
// not a 2-D enclosing rectangle, so callers can draw the projected 3-D box.
::PBench.ApiControl.InstanceBBoxEdges <- [
    [0, 1], [0, 2], [0, 4],
    [1, 3], [1, 5],
    [2, 3], [2, 6],
    [3, 7],
    [4, 5], [4, 6],
    [5, 7],
    [6, 7]
];

::PBench.ApiControl.ProjectWorldPoint <- function(
    point,
    eye,
    basis,
    halfHorizontalTan,
    halfVerticalTan) {
    local diff = point - eye;
    local z = basis.forward.Dot(diff);
    if (z <= 0.001) {
        return null;
    }
    return {
        u = 0.5 + 0.5 * (basis.right.Dot(diff) / z) / halfHorizontalTan,
        v = 0.5 - 0.5 * (basis.up.Dot(diff) / z) / halfVerticalTan,
        z = z
    };
};

// Clip one world-space segment against a camera-space half-space expressed as
// planeNormal.Dot(point - eye) + planeOffset >= 0.
::PBench.ApiControl.ClipWorldSegmentAgainstPlane <- function(
    pointA,
    pointB,
    eye,
    planeNormal,
    planeOffset) {
    if (pointA == null || pointB == null || eye == null || planeNormal == null) {
        return null;
    }

    local distanceA = planeNormal.Dot(pointA - eye) + planeOffset;
    local distanceB = planeNormal.Dot(pointB - eye) + planeOffset;
    if (distanceA < 0.0 && distanceB < 0.0) {
        return null;
    }

    if (distanceA < 0.0 || distanceB < 0.0) {
        local t = distanceA / (distanceA - distanceB);
        local intersection = pointA + (pointB - pointA) * t;
        if (distanceA < 0.0) {
            pointA = intersection;
        }
        else {
            pointB = intersection;
        }
    }

    return [pointA, pointB];
};

// Return the portion of a world-space segment that lies inside the camera
// frustum.  Clip before perspective division so a line that is only partly
// visible produces exactly its visible sub-segment rather than a huge or
// mirrored screen-space line.
::PBench.ApiControl.ClipWorldSegmentToViewFrustum <- function(
    pointA,
    pointB,
    eye,
    basis,
    halfHorizontalTan,
    halfVerticalTan) {
    if (pointA == null || pointB == null || eye == null || basis == null
        || halfHorizontalTan <= 0.0 || halfVerticalTan <= 0.0) {
        return null;
    }

    local nearPlane = ::PBench.ApiControl.InstanceBBoxNearPlane;
    local clipPlanes = [
        // forward distance >= nearPlane
        [basis.forward, -nearPlane],
        // -horizontal extent <= camera X <= horizontal extent
        [basis.right + basis.forward * halfHorizontalTan, 0.0],
        [basis.right * -1.0 + basis.forward * halfHorizontalTan, 0.0],
        // -vertical extent <= camera Y <= vertical extent
        [basis.up + basis.forward * halfVerticalTan, 0.0],
        [basis.up * -1.0 + basis.forward * halfVerticalTan, 0.0]
    ];
    foreach (clipPlane in clipPlanes) {
        local clipped = ::PBench.ApiControl.ClipWorldSegmentAgainstPlane(
            pointA,
            pointB,
            eye,
            clipPlane[0],
            clipPlane[1]);
        if (clipped == null) {
            return null;
        }
        pointA = clipped[0];
        pointB = clipped[1];
    }

    return [pointA, pointB];
};

::PBench.ApiControl.ClipAndProjectWorldSegment <- function(
    pointA,
    pointB,
    eye,
    basis,
    halfHorizontalTan,
    halfVerticalTan) {
    local clipped = ::PBench.ApiControl.ClipWorldSegmentToViewFrustum(
        pointA,
        pointB,
        eye,
        basis,
        halfHorizontalTan,
        halfVerticalTan);
    if (clipped == null) {
        return null;
    }

    local projectedA = ::PBench.ApiControl.ProjectWorldPoint(
        clipped[0], eye, basis, halfHorizontalTan, halfVerticalTan);
    local projectedB = ::PBench.ApiControl.ProjectWorldPoint(
        clipped[1], eye, basis, halfHorizontalTan, halfVerticalTan);
    if (projectedA == null || projectedB == null) {
        return null;
    }
    return [projectedA, projectedB];
};

// This is the direct-frustum portion of Entity.IsPointInPlayerFrustum, but
// accepts the view values already read once for the current bbox batch. Do not
// call PlayerView from inside an entity/corner loop: on dense maps that can
// exceed Source's per-script execution budget.
::PBench.ApiControl.IsPointInCachedFrustum <- function(
    point,
    eye,
    basis,
    maxDistance,
    halfHorizontalTan,
    halfVerticalTan) {
    if (point == null || eye == null || basis == null) {
        return false;
    }

    local diff = point - eye;
    local distance = ::PBench.Entity.VectorLength(diff);
    if (distance <= 0.001 || distance > maxDistance) {
        return false;
    }

    local forwardDistance = basis.forward.Dot(diff);
    if (forwardDistance <= 0.001) {
        return false;
    }

    local horizontal = basis.right.Dot(diff) / forwardDistance;
    local vertical = basis.up.Dot(diff) / forwardDistance;
    return ::PBench.Entity.Abs(horizontal) <= halfHorizontalTan
        && ::PBench.Entity.Abs(vertical) <= halfVerticalTan;
};

// Return true when the direct ray to a candidate bbox corner is clear. Glass
// panels commonly pair visible geometry with func_clip_vphysics; skip those
// transparent collision volumes while retaining ordinary world/entity
// occlusion. A trace may also stop just before the requested corner because
// it hits the target's own collision surface, so accept an endpoint tolerance.
::PBench.ApiControl.IsCachedFrustumPointUnoccluded <- function(
    point,
    eye,
    playerEnt,
    traceTolerance = 8.0,
    traceContext = null) {
    if (point == null || eye == null) {
        return false;
    }
    local distance = ::PBench.Entity.VectorLength(point - eye);
    if (distance <= 0.001) {
        return false;
    }

    try {
        if ("TransparentTraceClear" in ::PBench.Entity) {
            return ::PBench.Entity.TransparentTraceClear(
                eye,
                point,
                playerEnt,
                traceTolerance, 8, traceContext);
        }
        // Fallback when only basic line tracing is available.
        local fraction = TraceLine(eye, point, playerEnt);
        return fraction >= 1.0
            || distance * (1.0 - fraction) <= traceTolerance;
    }
    catch (e) {
        return false;
    }
};

::PBench.ApiControl.ProjectedPointJson <- function(point) {
    // Four decimal places are sub-pixel at a 1280-wide frame (0.128 px), and
    // keep a one-entity netconsole response below Portal's short print limit.
    local u = floor(point.u * 10000.0 + (point.u >= 0.0 ? 0.5 : -0.5)) / 10000.0;
    local v = floor(point.v * 10000.0 + (point.v >= 0.0 ? 0.5 : -0.5)) / 10000.0;
    return "[" + u + "," + v + "]";
};

::PBench.ApiControl.InstanceBBoxBatchBegin <- "__PBENCH_INSTANCE_BBOX_BEGIN__";
::PBench.ApiControl.InstanceBBoxBatchInstance <- "__PBENCH_INSTANCE_BBOX_INSTANCE__";
::PBench.ApiControl.InstanceBBoxBatchError <- "__PBENCH_INSTANCE_BBOX_ERROR__";
::PBench.ApiControl.InstanceBBoxBatchEnd <- "__PBENCH_INSTANCE_BBOX_END__";
::PBench.ApiControl.InstanceBBoxVisibilityAllCorners <- 0;
::PBench.ApiControl.InstanceBBoxVisibilityNearestCorner <- 1;
// Numerical near plane used only for bbox-overlay projection.  It sits ahead
// of ProjectWorldPoint's 0.001 floor to keep clipped screen coordinates stable.
::PBench.ApiControl.InstanceBBoxNearPlane <- 0.01;

::PBench.ApiControl.VisibleDeviceEntityJson <- function(
    ent,
    classname,
    playerEnt,
    eye,
    basis,
    maxDistance,
    halfHorizontalTan,
    halfVerticalTan,
    visibilityMode = ::PBench.ApiControl.InstanceBBoxVisibilityAllCorners,
    corners = null,
    traceContext = null) {
    if (corners == null) corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
    if (corners.len() != 8) {
        return null;
    }
    if (traceContext == null) traceContext = ::PBench.Entity.CreateTraceContext();

    local hasVisibleCorner = false;
    if (visibilityMode == ::PBench.ApiControl.InstanceBBoxVisibilityNearestCorner) {
        local nearestCorner = null;
        local nearestDistance = null;
        foreach (corner in corners) {
            if (corner == null) {
                continue;
            }
            local distance = ::PBench.Entity.VectorLength(corner - eye);
            if (nearestCorner == null || distance < nearestDistance) {
                nearestCorner = corner;
                nearestDistance = distance;
            }
        }
        hasVisibleCorner = ::PBench.ApiControl.IsPointInCachedFrustum(
            nearestCorner,
            eye,
            basis,
            maxDistance,
            halfHorizontalTan,
            halfVerticalTan)
            && ::PBench.ApiControl.IsCachedFrustumPointUnoccluded(
                nearestCorner,
                eye,
                playerEnt, 8.0, traceContext);
    }
    else {
        foreach (corner in corners) {
            if (!::PBench.ApiControl.IsPointInCachedFrustum(
                corner,
                eye,
                basis,
                maxDistance,
                halfHorizontalTan,
                halfVerticalTan)) {
                continue;
            }
            if (::PBench.ApiControl.IsCachedFrustumPointUnoccluded(
                corner,
                eye,
                playerEnt, 8.0, traceContext)) {
                hasVisibleCorner = true;
                break;
            }
        }
    }
    if (!hasVisibleCorner) {
        return null;
    }

    local json = "{\"entity_index\":" + ::PBench.Entity.GetIndex(ent);
    json += ",\"targetname\":" + ::PBench.Json.String(::PBench.Entity.GetName(ent));
    json += ",\"classname\":" + ::PBench.Json.String(classname);
    json += "}";
    return json;
};

::PBench.ApiControl.PrintVisibleDeviceEntities <- function(
    classnames,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    visibilityMode = ::PBench.ApiControl.InstanceBBoxVisibilityAllCorners,
    fovDegrees = ::PBench.Entity.actual_hfov) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);

    if (maxDistance <= 0.0 || aspectRatio <= 0.0 || fovDegrees <= 0.0) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":\"invalid projection parameters\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }
    if (visibilityMode != ::PBench.ApiControl.InstanceBBoxVisibilityAllCorners
        && visibilityMode != ::PBench.ApiControl.InstanceBBoxVisibilityNearestCorner) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":\"invalid visibility mode\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }

    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (playerEnt == null || eye == null || basis == null) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":\"player view unavailable\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }

    if (typeof classnames != "array") {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":\"classnames must be an array\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }

    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    local halfVerticalTan = halfHorizontalTan / aspectRatio;
    local traceContext = ::PBench.Entity.CreateTraceContext();
    foreach (classname in classnames) {
        if (typeof classname != "string" || classname.len() == 0) {
            printl(::PBench.ApiControl.InstanceBBoxBatchError
                + "{\"error\":\"classnames must contain non-empty strings\"}");
            printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
            return;
        }

        local ent = null;
        while ((ent = Entities.FindByClassname(ent, classname)) != null) {
            local itemJson = ::PBench.ApiControl.VisibleDeviceEntityJson(
                ent,
                classname,
                playerEnt,
                eye,
                basis,
                maxDistance,
                halfHorizontalTan,
                halfVerticalTan,
                visibilityMode, null, traceContext);
            if (itemJson != null) {
                printl(::PBench.ApiControl.InstanceBBoxBatchInstance + itemJson);
            }
        }
    }

    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.ApiControl.FindDeviceEntity <- function(
    entityIndex,
    classname,
    targetName = null) {
    if (typeof classname != "string") {
        return null;
    }
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, classname)) != null) {
        if (entityIndex >= 0 && ::PBench.Entity.GetIndex(ent) != entityIndex) {
            continue;
        }
        if (targetName != null && ::PBench.Entity.GetName(ent) != targetName) {
            continue;
        }
        return ent;
    }
    return null;
};

::PBench.ApiControl.ProjectDeviceEntityBBoxJson <- function(
    ent,
    classname,
    eye,
    basis,
    halfHorizontalTan,
    halfVerticalTan,
    corners = null) {
    if (corners == null) corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
    if (corners.len() != 8) {
        return null;
    }
    local segmentJson = "[";
    local firstSegment = true;
    foreach (edge in ::PBench.ApiControl.InstanceBBoxEdges) {
        local projectedSegment = ::PBench.ApiControl.ClipAndProjectWorldSegment(
            corners[edge[0]],
            corners[edge[1]],
            eye,
            basis,
            halfHorizontalTan,
            halfVerticalTan);
        if (projectedSegment == null) {
            continue;
        }
        if (!firstSegment) segmentJson += ",";
        segmentJson += "["
            + ::PBench.ApiControl.ProjectedPointJson(projectedSegment[0])
            + ","
            + ::PBench.ApiControl.ProjectedPointJson(projectedSegment[1])
            + "]";
        firstSegment = false;
    }
    segmentJson += "]";
    local json = "{\"entity_index\":" + ::PBench.Entity.GetIndex(ent);
    json += ",\"targetname\":" + ::PBench.Json.String(::PBench.Entity.GetName(ent));
    json += ",\"classname\":" + ::PBench.Json.String(classname);
    json += ",\"segments\":" + segmentJson + "}";
    return json;
};

::PBench.ApiControl.PrintProjectedDeviceEntityBBox <- function(
    entityIndex,
    classname,
    targetName = null,
    aspectRatio = ::PBench.Entity.AspectRatio,
    fovDegrees = ::PBench.Entity.actual_hfov) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (playerEnt == null || eye == null || basis == null || aspectRatio <= 0.0 || fovDegrees <= 0.0) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError + "{\"error\":\"player view unavailable\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }
    local ent = ::PBench.ApiControl.FindDeviceEntity(entityIndex, classname, targetName);
    if (ent != null) {
        local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
        local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
        local halfVerticalTan = halfHorizontalTan / aspectRatio;
        local itemJson = ::PBench.ApiControl.ProjectDeviceEntityBBoxJson(
            ent, classname, eye, basis, halfHorizontalTan, halfVerticalTan);
        if (itemJson != null) printl(::PBench.ApiControl.InstanceBBoxBatchInstance + itemJson);
    }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

// Project several already-identified entities from one consistent player view.
// Each ref is [entity_index, classname, targetname]. Missing/stale refs are simply
// omitted; callers validate every emitted identity against their request.
::PBench.ApiControl.PrintProjectedDeviceEntityBBoxes <- function(
    refs,
    aspectRatio = ::PBench.Entity.AspectRatio,
    fovDegrees = ::PBench.Entity.actual_hfov) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    if (typeof refs != "array" || aspectRatio <= 0.0 || fovDegrees <= 0.0) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError + "{\"error\":\"invalid entity projection request\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }
    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (playerEnt == null || eye == null || basis == null) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError + "{\"error\":\"player view unavailable\"}");
        printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
        return;
    }
    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    local halfVerticalTan = halfHorizontalTan / aspectRatio;
    foreach (ref in refs) {
        if (typeof ref != "array" || ref.len() != 3 || typeof ref[1] != "string" || typeof ref[2] != "string") {
            printl(::PBench.ApiControl.InstanceBBoxBatchError + "{\"error\":\"invalid entity projection identity\"}");
            printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
            return;
        }
        local ent = ::PBench.ApiControl.FindDeviceEntity(ref[0], ref[1], ref[2]);
        if (ent == null) continue;
        local itemJson = ::PBench.ApiControl.ProjectDeviceEntityBBoxJson(
            ent, ref[1], eye, basis, halfHorizontalTan, halfVerticalTan);
        if (itemJson != null) printl(::PBench.ApiControl.InstanceBBoxBatchInstance + itemJson);
    }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.ApiControl.RequireSceneRegistry <- function() {
    if (!("MapEntity" in ::PBench) || !("Records" in ::PBench.MapEntity)
        || !("MapLoader" in ::PBench) || !::PBench.MapLoader.SpecRegistered) {
        throw "scene segmentation requires a completed init_pbench";
    }
};

// The manifest contains selectors, not a second cache of runtime handles.
::PBench.ApiControl.PrintSceneEntityRecords <- function(classnames, proposedEpoch) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        ::PBench.ApiControl.RequireSceneRegistry();
        if (typeof proposedEpoch != "string" || proposedEpoch.len() == 0) throw "invalid scene epoch";
        // Python supplies a UUID so a new map VM cannot reuse an old generation.
        if (::PBench.MapEntity.Epoch == null) ::PBench.MapEntity.Epoch = proposedEpoch;
        if (typeof classnames != "array") throw "classnames must be an array";
        local selected = {};
        foreach (classname in classnames) {
            if (typeof classname != "string" || classname.len() == 0)
                throw "classnames must contain non-empty strings";
            selected.rawset(classname, true);
        }
        printl(::PBench.ApiControl.InstanceBBoxBatchInstance
            + "{\"generation\":" + ::PBench.MapEntity.Generation
            + ",\"epoch\":" + ::PBench.Json.String(::PBench.MapEntity.Epoch) + "}");
        foreach (targetname, record in ::PBench.MapEntity.Records) {
            if (record.kind == "geometry" || !(record.classname in selected)) continue;
            local json = "{\"targetname\":" + ::PBench.Json.String(targetname);
            json += ",\"classname\":" + ::PBench.Json.String(record.classname) + "}";
            printl(::PBench.ApiControl.InstanceBBoxBatchInstance + json);
        }
    }
    catch (e) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":" + ::PBench.Json.String("" + e) + "}");
    }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.ApiControl.PrintSceneSegmentation <- function(
    targetnames, generation, epoch, maxDistance, aspectRatio,
    visibilityMode = ::PBench.ApiControl.InstanceBBoxVisibilityAllCorners,
    fovDegrees = ::PBench.Entity.actual_hfov) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        ::PBench.ApiControl.RequireSceneRegistry();
        if (generation != ::PBench.MapEntity.Generation || epoch != ::PBench.MapEntity.Epoch)
            throw "scene registry changed during segmentation";
        if (typeof targetnames != "array" || maxDistance <= 0.0 || aspectRatio <= 0.0 || fovDegrees <= 0.0)
            throw "invalid scene projection parameters";
        if (visibilityMode != ::PBench.ApiControl.InstanceBBoxVisibilityAllCorners
            && visibilityMode != ::PBench.ApiControl.InstanceBBoxVisibilityNearestCorner)
            throw "invalid visibility mode";
        local playerEnt = ::PBench.Player.Get();
        local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
        local basis = ::PBench.PlayerView.GetBasis(playerEnt);
        if (playerEnt == null || eye == null || basis == null) throw "player view unavailable";
        local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
        local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
        local halfVerticalTan = halfHorizontalTan / aspectRatio;
        local emitted = {};
        local traceContext = ::PBench.Entity.CreateTraceContext();
        foreach (targetname in targetnames) {
            local record = ::PBench.MapEntity.GetRecord(targetname);
            if (record == null) throw "unregistered scene entity: " + targetname;
            if (record.kind == "geometry") continue;
            local ent = ::PBench.MapEntity.Resolve(targetname);
            if (ent == null) continue;
            local index = ::PBench.Entity.GetIndex(ent);
            if (index in emitted) continue;
            local classname = ent.GetClassname();
            local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
            if (::PBench.ApiControl.VisibleDeviceEntityJson(
                ent, classname, playerEnt, eye, basis, maxDistance,
                halfHorizontalTan, halfVerticalTan, visibilityMode, corners, traceContext) == null) continue;
            local json = ::PBench.ApiControl.ProjectDeviceEntityBBoxJson(
                ent, classname, eye, basis, halfHorizontalTan, halfVerticalTan, corners);
            if (json != null) {
                json = json.slice(0, json.len() - 1) + ",\"scene_targetname\":"
                    + ::PBench.Json.String(targetname) + "}";
                emitted.rawset(index, true);
                printl(::PBench.ApiControl.InstanceBBoxBatchInstance + json);
            }
        }
    }
    catch (e) {
        printl(::PBench.ApiControl.InstanceBBoxBatchError
            + "{\"error\":" + ::PBench.Json.String("" + e) + "}");
    }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.ApiControlLoaded <- true;

printl("********** PBench Control API **********");
