printl("********** PBench Visibility **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Entity" in ::PBench)) {
    ::PBench.Entity <- {};
}
if (!("Visibility" in ::PBench)) {
    ::PBench.Visibility <- {};
}

::PBench.Entity.SourceFov <- 90.0;
::PBench.Entity.AspectRatio <- 16.0 / 9.0;
::PBench.Entity.BaseAspectRatio <- 4.0 / 3.0;

::PBench.Entity.SourceFovToActualHFov <- function(
    sourceFovDegrees = ::PBench.Entity.SourceFov,
    aspectRatio = ::PBench.Entity.AspectRatio,
    baseAspectRatio = ::PBench.Entity.BaseAspectRatio) {
    local halfSourceRad = ::PBench.Entity.DegToRad(sourceFovDegrees) * 0.5;
    local halfActualTan = (sin(halfSourceRad) / cos(halfSourceRad))
        * aspectRatio / baseAspectRatio;
    return ::PBench.Entity.RadToDeg(atan(halfActualTan)) * 2.0;
};

::PBench.Entity.actual_hfov <- ::PBench.Entity.SourceFovToActualHFov();

::PBench.Entity.ActualVFov <- function(
    actualHFovDegrees = ::PBench.Entity.actual_hfov,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    local halfHorizontalRad = ::PBench.Entity.DegToRad(actualHFovDegrees) * 0.5;
    local halfVerticalTan = (sin(halfHorizontalRad) / cos(halfHorizontalRad))
        / aspectRatio;
    return ::PBench.Entity.RadToDeg(atan(halfVerticalTan)) * 2.0;
};

::PBench.Entity.PrintFovDebug <- function() {
    printl("PBench fov debug:"
        + " sourceFov=" + ::PBench.Entity.SourceFov
        + " actual_hfov=" + ::PBench.Entity.actual_hfov
        + " actual_vfov=" + ::PBench.Entity.ActualVFov()
        + " aspectRatio=" + ::PBench.Entity.AspectRatio
        + " baseAspectRatio=" + ::PBench.Entity.BaseAspectRatio);
};

::PBench.Entity.AnglesToBasis <- function(angles) {
    if (angles == null) {
        return null;
    }

    local pitch = ::PBench.Entity.DegToRad(angles.x);
    local yaw = ::PBench.Entity.DegToRad(angles.y);
    local roll = ::PBench.Entity.DegToRad(angles.z);

    local sp = sin(pitch);
    local cp = cos(pitch);
    local sy = sin(yaw);
    local cy = cos(yaw);
    local sr = sin(roll);
    local cr = cos(roll);

    local forward = Vector(cp * cy, cp * sy, -sp);
    local right = Vector(
        (-sr * sp * cy) + (-cr * -sy),
        (-sr * sp * sy) + (-cr * cy),
        -sr * cp);
    local up = Vector(
        (cr * sp * cy) + (-sr * -sy),
        (cr * sp * sy) + (-sr * cy),
        cr * cp);

    return {
        forward = forward,
        right = right,
        left = right * -1.0,
        up = up
    };
};

::PBench.Entity.LocalPointToWorld <- function(origin, basis, point) {
    if (origin == null || basis == null || point == null) {
        return null;
    }
    return origin
        + basis.forward * point.x
        // + basis.right * point.y
        + basis.left * point.y
        + basis.up * point.z;
};

// Source stores entity bounding-box coordinates with +Y pointing left.  Keep
// that engine convention separate from PBench's public local convention,
// where +Y points right.
::PBench.Entity.EngineLocalPointToWorld <- function(origin, basis, point) {
    if (origin == null || basis == null || point == null) {
        return null;
    }
    return origin
        + basis.forward * point.x
        + basis.left * point.y
        + basis.up * point.z;
};

::PBench.Entity.GetEntityLocalBasis <- function(ent) {
    if (ent == null) {
        return null;
    }

    // Use one proper local-to-world rotation for model-space coordinates.
    // Portal 2's native GetLeftVector() can return the opposite of the +Y
    // axis from GetAngles(); using it directly reflects asymmetric bounds.
    local angleBasis = ::PBench.Entity.AnglesToBasis(::PBench.Entity.GetAngles(ent));
    if (angleBasis != null) {
        return angleBasis;
    }

    try {
        local forward = ent.GetForwardVector();
        local up = ent.GetUpVector();
        local left = up.Cross(forward);
        left.Norm();
        local right = left * -1.0;
        return {
            forward = forward,
            left = left,
            right = right,
            up = up
        };
    }
    catch (e) {
    }

    return null;
};

::PBench.Entity.GetVisibilitySamplePoints <- function(ent) {
    local points = [];
    local origin = ::PBench.Entity.GetOrigin(ent);
    if (origin == null) {
        return points;
    }

    local mins = ::PBench.Entity.GetBoundingMins(ent);
    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    if (mins == null || maxs == null) {
        points.append(origin);
        return points;
    }

    // projected_wall_entity reports bbox offsets in world-axis order, so
    // applying the entity's local rotation would rotate them a second time.
    if (::PBench.Entity.GetClassname(ent) == "projected_wall_entity") {
        points.append(origin + (mins + maxs) * 0.5);
        foreach (x in [mins.x, maxs.x]) {
            foreach (y in [mins.y, maxs.y]) {
                foreach (z in [mins.z, maxs.z]) {
                    points.append(origin + Vector(x, y, z));
                }
            }
        }
        return points;
    }

    local basis = ::PBench.Entity.GetEntityLocalBasis(ent);
    if (basis == null) {
        points.append(origin);
        return points;
    }

    local center = ::PBench.Entity.EngineLocalPointToWorld(
        origin,
        basis,
        (mins + maxs) * 0.5);
    points.append(center);

    foreach (x in [mins.x, maxs.x]) {
        foreach (y in [mins.y, maxs.y]) {
            foreach (z in [mins.z, maxs.z]) {
                points.append(::PBench.Entity.EngineLocalPointToWorld(
                    origin,
                    basis,
                    Vector(x, y, z)));
            }
        }
    }

    return points;
};

// Return the eight *oriented* world-space corners of an entity's local
// bounding box.  This deliberately does not use origin + mins/maxs: that
// shortcut is incorrect for entities whose collision/model bounds rotate with
// the entity (for example doors and weighted cubes).
::PBench.Entity.AdjustWorldBoundingBoxLocalBounds <- function(ent, mins, maxs) {
    if (ent == null || mins == null || maxs == null) {
        return null;
    }

    local classname = ::PBench.Entity.GetClassname(ent);
    if (classname == "env_portal_laser"
        && ::PBench.Entity.GetModelName(ent) == "models/props/laser_emitter_center.mdl") {
        // Calibrated rear plane in entity-local coordinates.
        return {
            mins = Vector(16.031, mins.y, mins.z),
            maxs = maxs
        };
    }
    if (classname == "prop_laser_catcher"
        && ::PBench.Entity.GetModelName(ent) == "models/props/laser_catcher_center.mdl") {
        // Calibrated rear plane in entity-local coordinates.
        return {
            mins = Vector(16.03125, mins.y, mins.z),
            maxs = maxs
        };
    }
    if (classname == "prop_laser_relay"
        && ::PBench.Entity.GetModelName(ent) == "models/props/laser_receptacle.mdl") {
        // Calibrated bottom plane in entity-local coordinates.
        return {
            mins = Vector(mins.x, mins.y, -0.96875),
            maxs = maxs
        };
    }
    if (classname == "prop_tractor_beam"
        && ::PBench.Entity.GetModelName(ent) == "models/props_ingame/tractor_beam_128.mdl") {
        // Calibrated rear plane in entity-local coordinates.
        return {
            mins = Vector(4.03, mins.y, mins.z),
            maxs = maxs
        };
    }
    if (classname == "prop_floor_button") {
        // Match the floor-button visual height to the ball-button reference
        // range measured from button21-button, expressed in this entity's
        // local coordinates.
        return {
            mins = Vector(mins.x, mins.y, -6.250002),
            maxs = Vector(maxs.x, maxs.y, 17.3133)
        };
    }
    if (classname == "prop_portal") {
        return {
            mins = Vector(0.0, mins.y, mins.z),
            maxs = Vector(1.0, maxs.y, maxs.z)
        };
    }
    if (classname == "prop_testchamber_door") {
        return {
            mins = Vector(-21.0, -64.0, 0.0),
            maxs = Vector(21.0, 64.0, 108.0)
        };
    }

    return {
        mins = mins,
        maxs = maxs
    };
};

::PBench.Entity.GetWorldBoundingBoxCorners <- function(ent) {
    local corners = [];
    local origin = ::PBench.Entity.GetOrigin(ent);
    local mins = ::PBench.Entity.GetBoundingMins(ent);
    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    if (origin == null || mins == null || maxs == null) {
        return corners;
    }

    // projected_wall_entity bbox values are already world-axis offsets from
    // its origin.  Do not transform them through the entity's local basis.
    if (::PBench.Entity.GetClassname(ent) == "projected_wall_entity") {
        foreach (x in [mins.x, maxs.x]) {
            foreach (y in [mins.y, maxs.y]) {
                foreach (z in [mins.z, maxs.z]) {
                    corners.append(origin + Vector(x, y, z));
                }
            }
        }
        return corners;
    }

    local basis = ::PBench.Entity.GetEntityLocalBasis(ent);
    if (basis == null) {
        return corners;
    }

    local adjustedBounds = ::PBench.Entity.AdjustWorldBoundingBoxLocalBounds(
        ent, mins, maxs);
    if (adjustedBounds == null) {
        return corners;
    }
    mins = adjustedBounds.mins;
    maxs = adjustedBounds.maxs;

    foreach (x in [mins.x, maxs.x]) {
        foreach (y in [mins.y, maxs.y]) {
            foreach (z in [mins.z, maxs.z]) {
                corners.append(::PBench.Entity.EngineLocalPointToWorld(
                    origin,
                    basis,
                    Vector(x, y, z)));
            }
        }
    }

    return corners;
};

::PBench.Entity.IsPointVisibleToPlayer <- function(
    point,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    playerEnt = null,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    if (point == null) {
        return false;
    }

    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    if (playerEnt == null) {
        return false;
    }

    if (!::PBench.Entity.IsPointInPlayerFrustum(
        point,
        fovDegrees,
        maxDistance,
        playerEnt,
        aspectRatio)) {
        return false;
    }

    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    if (eye == null) {
        return false;
    }

    local diff = point - eye;
    local dist = ::PBench.Entity.VectorLength(diff);
    if (dist <= 0.001) {
        return false;
    }

    local frac = TraceLine(eye, point, playerEnt);
    if (frac >= 1.0) {
        return true;
    }

    return (dist * (1.0 - frac)) <= traceTolerance;
};

::PBench.Entity.IsPCapturePortalTraceAvailable <- function() {
    return ("PCaptureLibInited" in getroottable())
        && ("TracePlus" in getroottable())
        && ("Bbox" in TracePlus)
        && ("entLib" in getroottable())
        && ("math" in getroottable())
        && ("vector" in math)
        && ("rotate" in math.vector)
        && ("unrotate" in math.vector);
};

::PBench.Entity.GetPcapPortalPartner <- function(portal) {
    if (portal == null || !::PBench.Entity.IsPCapturePortalTraceAvailable()) {
        return null;
    }

    try {
        local pcapPortal = entLib.FromEntity(portal);
        if (pcapPortal == null || !pcapPortal.IsValid()) {
            return null;
        }
        if (pcapPortal.IsTraceIgnored()) {
            return null;
        }
        if (pcapPortal.GetHealth() == 9999) {
            return null;
        }

        local partner = pcapPortal.GetPartnerInstance();
        if (partner == null || !partner.IsValid() || partner.IsTraceIgnored()) {
            return null;
        }
        if (partner.GetHealth() == 9999) {
            return null;
        }
        return partner;
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.GetAbsBBoxMins <- function(ent) {
    local origin = ::PBench.Entity.GetOrigin(ent);
    if (origin == null) {
        return null;
    }

    try {
        if ("entLib" in getroottable()) {
            local pcapEnt = entLib.FromEntity(ent);
            if (pcapEnt != null && pcapEnt.IsValid()) {
                return origin + pcapEnt.CreateAABB(0);
            }
        }
    }
    catch (e) {
    }

    local mins = ::PBench.Entity.GetBoundingMins(ent);
    if (mins == null) {
        return null;
    }
    return origin + mins;
};

::PBench.Entity.GetAbsBBoxMaxs <- function(ent) {
    local origin = ::PBench.Entity.GetOrigin(ent);
    if (origin == null) {
        return null;
    }

    try {
        if ("entLib" in getroottable()) {
            local pcapEnt = entLib.FromEntity(ent);
            if (pcapEnt != null && pcapEnt.IsValid()) {
                return origin + pcapEnt.CreateAABB(7);
            }
        }
    }
    catch (e) {
    }

    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    if (maxs == null) {
        return null;
    }
    return origin + maxs;
};

::PBench.Entity.ExpandBBoxMins <- function(mins, amount) {
    return Vector(mins.x - amount, mins.y - amount, mins.z - amount);
};

::PBench.Entity.ExpandBBoxMaxs <- function(maxs, amount) {
    return Vector(maxs.x + amount, maxs.y + amount, maxs.z + amount);
};

::PBench.Entity.RayAabbRange <- function(start, end, mins, maxs) {
    local dir = end - start;
    local tEnter = 0.0;
    local tExit = 1.0;
    local eps = 0.000001;

    if (::PBench.Entity.Abs(dir.x) < eps) {
        if (start.x < mins.x || start.x > maxs.x) {
            return null;
        }
    }
    else {
        local inv = 1.0 / dir.x;
        local t1 = (mins.x - start.x) * inv;
        local t2 = (maxs.x - start.x) * inv;
        if (t1 > t2) {
            local tmp = t1;
            t1 = t2;
            t2 = tmp;
        }
        if (t1 > tEnter) {
            tEnter = t1;
        }
        if (t2 < tExit) {
            tExit = t2;
        }
        if (tEnter > tExit) {
            return null;
        }
    }

    if (::PBench.Entity.Abs(dir.y) < eps) {
        if (start.y < mins.y || start.y > maxs.y) {
            return null;
        }
    }
    else {
        local invY = 1.0 / dir.y;
        local ty1 = (mins.y - start.y) * invY;
        local ty2 = (maxs.y - start.y) * invY;
        if (ty1 > ty2) {
            local tmpY = ty1;
            ty1 = ty2;
            ty2 = tmpY;
        }
        if (ty1 > tEnter) {
            tEnter = ty1;
        }
        if (ty2 < tExit) {
            tExit = ty2;
        }
        if (tEnter > tExit) {
            return null;
        }
    }

    if (::PBench.Entity.Abs(dir.z) < eps) {
        if (start.z < mins.z || start.z > maxs.z) {
            return null;
        }
    }
    else {
        local invZ = 1.0 / dir.z;
        local tz1 = (mins.z - start.z) * invZ;
        local tz2 = (maxs.z - start.z) * invZ;
        if (tz1 > tz2) {
            local tmpZ = tz1;
            tz1 = tz2;
            tz2 = tmpZ;
        }
        if (tz1 > tEnter) {
            tEnter = tz1;
        }
        if (tz2 < tExit) {
            tExit = tz2;
        }
        if (tEnter > tExit) {
            return null;
        }
    }

    if (tExit < 0.0 || tEnter > 1.0) {
        return null;
    }
    if (tEnter < 0.0) {
        tEnter = 0.0;
    }
    if (tExit > 1.0) {
        tExit = 1.0;
    }

    return {
        hit = true,
        enter = tEnter,
        exit = tExit
    };
};

// Keep this context local to one synchronous query/batch. Build bounds lazily
// on the first obstructed ray; clear rays never need to enumerate clips.
::PBench.Entity.CreateTraceContext <- function() {
    return { clips = null };
};

::PBench.Entity.TraceContextForVisibility <- function(context) {
    if (!("trace_context" in context) || context.trace_context == null) {
        context.rawset("trace_context", ::PBench.Entity.CreateTraceContext());
    }
    return context.trace_context;
};

::PBench.Entity.GetTransparentClipBounds <- function(traceContext) {
    if (traceContext.clips != null) {
        return traceContext.clips;
    }
    local clips = [];
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "func_clip_vphysics")) != null) {
        local mins = ::PBench.Entity.GetAbsBBoxMins(ent);
        local maxs = ::PBench.Entity.GetAbsBBoxMaxs(ent);
        if (mins != null && maxs != null) {
            clips.append({ ent = ent, mins = mins, maxs = maxs });
        }
    }
    traceContext.clips = clips;
    return clips;
};

::PBench.Entity.FindTransparentClipAtTraceHit <- function(
    hitPos,
    start,
    end,
    searchRadius = 64.0,
    bboxPadding = 2.0,
    traceContext = null) {
    local bestEnt = null;
    local bestRange = null;
    local bestEnter = 999999.0;
    if (traceContext == null) traceContext = ::PBench.Entity.CreateTraceContext();
    local traceDist = ::PBench.Entity.VectorLength(end - start);
    local hitFrac = 0.0;
    if (traceDist > 0.001) {
        hitFrac = ::PBench.Entity.VectorLength(hitPos - start) / traceDist;
    }

    foreach (clip in ::PBench.Entity.GetTransparentClipBounds(traceContext)) {
        // A callback may remove an entity even within a batch. Never skip
        // an obstruction using geometry from a handle that is no longer valid.
        local valid = false;
        try { valid = clip.ent.IsValid(); } catch (e) {}
        if (!valid) {
            continue;
        }

        local range = ::PBench.Entity.RayAabbRange(
            start,
            end,
            ::PBench.Entity.ExpandBBoxMins(clip.mins, bboxPadding),
            ::PBench.Entity.ExpandBBoxMaxs(clip.maxs, bboxPadding));
        if (range == null) {
            continue;
        }
        if (range.enter > hitFrac + 0.05 || range.exit < hitFrac - 0.05) {
            continue;
        }
        if (range.enter < bestEnter) {
            bestEnter = range.enter;
            bestEnt = clip.ent;
            bestRange = range;
        }
    }

    if (bestEnt == null) {
        return null;
    }

    return {
        ent = bestEnt,
        range = bestRange
    };
};

::PBench.Entity.TransparentTraceClear <- function(
    start,
    end,
    ignoreEnt = null,
    traceTolerance = 24.0,
    maxSkips = 8,
    traceContext = null) {
    if (start == null || end == null) {
        return false;
    }

    if (traceContext == null) traceContext = ::PBench.Entity.CreateTraceContext();
    local curStart = start;
    for (local i = 0; i <= maxSkips; i += 1) {
        local diff = end - curStart;
        local dist = ::PBench.Entity.VectorLength(diff);
        if (dist <= traceTolerance) {
            return true;
        }

        local frac = TraceLine(curStart, end, ignoreEnt);
        if (frac >= 1.0) {
            return true;
        }

        local hitPos = curStart + diff * frac;
        if (::PBench.Entity.VectorLength(end - hitPos) <= traceTolerance) {
            return true;
        }

        local clipInfo = ::PBench.Entity.FindTransparentClipAtTraceHit(
            hitPos,
            curStart,
            end, 64.0, 2.0, traceContext);
        if (clipInfo == null) {
            return false;
        }

        local dir = diff * (1.0 / dist);
        local nextStart = curStart + diff * clipInfo.range.exit + dir * 2.0;
        if (::PBench.Entity.VectorLength(nextStart - curStart) <= 0.1) {
            return false;
        }
        curStart = nextStart;
    }

    return false;
};

::PBench.Entity.PortalVirtualPoint <- function(point, entryPortal, exitPortal) {
    local exitOffset = math.vector.unrotate(
        point - exitPortal.GetOrigin(),
        exitPortal.GetAngles());
    local entryOffset = Vector(-exitOffset.x, -exitOffset.y, exitOffset.z);
    return entryPortal.GetOrigin()
        + math.vector.rotate(entryOffset, entryPortal.GetAngles());
};

::PBench.Entity.PortalTransformPoint <- function(point, fromPortal, toPortal) {
    local offset = math.vector.unrotate(
        point - fromPortal.GetOrigin(),
        fromPortal.GetAngles());
    offset = Vector(-offset.x, -offset.y, offset.z);
    return toPortal.GetOrigin()
        + math.vector.rotate(offset, toPortal.GetAngles());
};

::PBench.Entity.IsPointOnPortalAperture <- function(
    point,
    portal,
    normalLimit = 24.0,
    horizontalLimit = 48.0,
    verticalLimit = 72.0) {
    local localPoint = math.vector.unrotate(
        point - portal.GetOrigin(),
        portal.GetAngles());

    if (::PBench.Entity.Abs(localPoint.x) > normalLimit) {
        return false;
    }

    local h = localPoint.y / horizontalLimit;
    local v = localPoint.z / verticalLimit;
    return (h * h + v * v) <= 1.35;
};

::PBench.Entity.TransparentTraceToPortal <- function(
    start,
    end,
    ignoreEnt,
    entryPortal,
    traceTolerance = 24.0,
    maxSkips = 8,
    traceContext = null) {
    if (start == null || end == null || entryPortal == null) {
        return null;
    }

    if (traceContext == null) traceContext = ::PBench.Entity.CreateTraceContext();
    local curStart = start;
    for (local i = 0; i <= maxSkips; i += 1) {
        local diff = end - curStart;
        local dist = ::PBench.Entity.VectorLength(diff);
        if (dist <= 0.001) {
            return null;
        }

        local frac = TraceLine(curStart, end, ignoreEnt);
        if (frac >= 1.0) {
            return null;
        }

        local hitPos = curStart + diff * frac;
        if (::PBench.Entity.IsPointOnPortalAperture(hitPos, entryPortal)) {
            return hitPos;
        }

        local clipInfo = ::PBench.Entity.FindTransparentClipAtTraceHit(
            hitPos,
            curStart,
            end, 64.0, 2.0, traceContext);
        if (clipInfo == null) {
            return null;
        }

        local dir = diff * (1.0 / dist);
        local nextStart = curStart + diff * clipInfo.range.exit + dir * 2.0;
        if (::PBench.Entity.VectorLength(nextStart - curStart) <= 0.1) {
            return null;
        }
        curStart = nextStart;
    }

    return null;
};

::PBench.Entity.TraceResultToDebugJson <- function(label, result) {
    local hitEnt = null;
    local hitEntJson = "{\"hit\":false}";
    local hitClassname = null;
    local hitWorld = false;
    local didHit = false;
    local fraction = -1.0;
    local hitPos = null;

    try {
        didHit = result.DidHit();
    }
    catch (e) {
    }
    try {
        hitWorld = result.DidHitWorld();
    }
    catch (e2) {
    }
    try {
        fraction = result.GetFraction();
    }
    catch (e3) {
    }
    try {
        hitPos = result.GetHitPos();
    }
    catch (e4) {
    }
    try {
        hitEnt = result.GetEntity();
    }
    catch (e5) {
    }

    if (hitEnt != null) {
        try {
            hitClassname = hitEnt.GetClassname();
            hitEntJson = ::PBench.Entity.ToCompactJson(hitEnt.CBaseEntity);
        }
        catch (e6) {
            hitEntJson = "{\"hit\":false}";
        }
    }

    local json = "{";
    json += "\"label\":" + ::PBench.Json.String(label);
    json += ",\"did_hit\":" + didHit;
    json += ",\"did_hit_world\":" + hitWorld;
    json += ",\"fraction\":" + fraction;
    json += ",\"hit_pos\":" + ::PBench.Json.Vector(hitPos);
    json += ",\"hit_classname\":" + ::PBench.Json.String(hitClassname);
    json += ",\"hit_entity\":" + hitEntJson;
    json += "}";
    return json;
};

::PBench.Entity.PrintTransparentClipRayDebug <- function(start, end, hitPos) {
    local traceDist = ::PBench.Entity.VectorLength(end - start);
    local hitFrac = 0.0;
    if (traceDist > 0.001) {
        hitFrac = ::PBench.Entity.VectorLength(hitPos - start) / traceDist;
    }

    local printed = 0;
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "func_clip_vphysics")) != null) {
        local mins = ::PBench.Entity.GetAbsBBoxMins(ent);
        local maxs = ::PBench.Entity.GetAbsBBoxMaxs(ent);
        if (mins == null || maxs == null) {
            continue;
        }

        local range = ::PBench.Entity.RayAabbRange(
            start,
            end,
            ::PBench.Entity.ExpandBBoxMins(mins, 2.0),
            ::PBench.Entity.ExpandBBoxMaxs(maxs, 2.0));
        if (range == null) {
            continue;
        }

        local nearHit = range.enter <= hitFrac + 0.1
            && range.exit >= hitFrac - 0.1;
        if (!nearHit && printed >= 8) {
            continue;
        }

        printl("PBench transparent clip ray debug:"
            + " entity_index=" + ::PBench.Entity.GetIndex(ent)
            + " name=" + ::PBench.Entity.GetName(ent)
            + " origin=" + ::PBench.Entity.VectorStr(::PBench.Entity.GetOrigin(ent))
            + " mins=" + ::PBench.Entity.VectorStr(mins)
            + " maxs=" + ::PBench.Entity.VectorStr(maxs)
            + " hit_frac=" + hitFrac
            + " enter=" + range.enter
            + " exit=" + range.exit
            + " near_hit=" + nearHit);
        printed += 1;
    }

    if (printed == 0) {
        printl("PBench transparent clip ray debug: no func_clip_vphysics bbox intersects ray.");
    }
};

::PBench.Entity.PrintTraceBboxDebugToEntityByName <- function(targetname) {
    if (!::PBench.Entity.IsPCapturePortalTraceAvailable()) {
        printl("PBench trace bbox debug error: PCapture TracePlus is not available.");
        return;
    }

    local targetEnt = Entities.FindByName(null, targetname);
    if (targetEnt == null) {
        printl("PBench trace bbox debug error: target not found: " + targetname);
        return;
    }

    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local targetPoint = ::PBench.Entity.GetOrigin(targetEnt);
    if (playerEnt == null || eye == null || targetPoint == null) {
        printl("PBench trace bbox debug error: missing player/eye/target point.");
        return;
    }

    local defaultResult = null;
    try {
        defaultResult = TracePlus.Bbox(eye, targetPoint, playerEnt);
    }
    catch (e) {
        printl("PBench trace bbox debug error default TracePlus.Bbox failed: " + e);
    }

    printl("PBench trace bbox debug:"
        + " target=" + ::PBench.Json.String(targetname)
        + " eye=" + ::PBench.Entity.VectorStr(eye)
        + " target_point=" + ::PBench.Entity.VectorStr(targetPoint)
        + " trace_line_fraction=" + TraceLine(eye, targetPoint, playerEnt)
        + " transparent_clear=" + ::PBench.Entity.TransparentTraceClear(
            eye,
            targetPoint,
            playerEnt));
    local rawFrac = TraceLine(eye, targetPoint, playerEnt);
    if (rawFrac < 1.0) {
        ::PBench.Entity.PrintTransparentClipRayDebug(
            eye,
            targetPoint,
            eye + (targetPoint - eye) * rawFrac);
    }
    if (defaultResult != null) {
        printl(::PBench.Entity.TraceResultToDebugJson(
            "default",
            defaultResult));
    }
};

::PBench.Entity.IsPointVisibleToPlayerThroughPortal <- function(
    point,
    targetEnt,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    playerEnt = null,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    if (point == null || targetEnt == null) {
        return false;
    }
    local context = ::PBench.Entity.BuildVisibilityContext(
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio,
        playerEnt);
    if (context == null) {
        return false;
    }
    return ::PBench.Entity.IsPointVisibleThroughPortalWithContext(
        point,
        context,
        ::PBench.Entity.BuildTrackedPortalContext());
};

::PBench.Entity.IsPointInPlayerFrustum <- function(
    point,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    playerEnt = null,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    if (point == null) {
        return false;
    }

    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    if (playerEnt == null) {
        return false;
    }

    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (eye == null || basis == null) {
        return false;
    }

    local diff = point - eye;
    local dist = ::PBench.Entity.VectorLength(diff);
    if (dist <= 0.001 || dist > maxDistance) {
        return false;
    }

    local dir = diff * (1.0 / dist);
    local forwardAmount = basis.forward.Dot(dir);
    if (forwardAmount <= 0.001) {
        return false;
    }

    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    local halfVerticalTan = halfHorizontalTan / aspectRatio;
    local horizontal = basis.right.Dot(dir) / forwardAmount;
    local vertical = basis.up.Dot(dir) / forwardAmount;

    if (::PBench.Entity.Abs(horizontal) > halfHorizontalTan) {
        return false;
    }
    if (::PBench.Entity.Abs(vertical) > halfVerticalTan) {
        return false;
    }

    return true;
};

::PBench.Entity.BuildVisibilityContext <- function(
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    playerEnt = null) {
    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    if (playerEnt == null) {
        return null;
    }
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);
    if (eye == null || basis == null) {
        return null;
    }

    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    return {
        player = playerEnt,
        eye = eye,
        basis = basis,
        max_distance = maxDistance,
        trace_tolerance = traceTolerance,
        trace_context = ::PBench.Entity.CreateTraceContext(),
        half_horizontal_tan = halfHorizontalTan,
        half_vertical_tan = halfHorizontalTan / aspectRatio
    };
};

::PBench.Entity.IsPointInVisibilityContext <- function(point, context) {
    if (point == null || context == null) {
        return false;
    }
    local diff = point - context.eye;
    local dist = ::PBench.Entity.VectorLength(diff);
    if (dist <= 0.001 || dist > context.max_distance) {
        return false;
    }

    local dir = diff * (1.0 / dist);
    local forwardAmount = context.basis.forward.Dot(dir);
    if (forwardAmount <= 0.001) {
        return false;
    }
    local horizontal = context.basis.right.Dot(dir) / forwardAmount;
    local vertical = context.basis.up.Dot(dir) / forwardAmount;
    return ::PBench.Entity.Abs(horizontal) <= context.half_horizontal_tan
        && ::PBench.Entity.Abs(vertical) <= context.half_vertical_tan;
};

::PBench.Entity.PointDistanceSquared <- function(point, origin) {
    local diff = point - origin;
    return diff.Dot(diff);
};

::PBench.Entity.OrderVisibilityPoints <- function(points, context) {
    local ordered = [];
    if (points == null || points.len() == 0) {
        return ordered;
    }

    // Entity sample points put the bbox center first. Keep it first, then try
    // nearer corners before farther corners to find common visible faces early.
    ordered.push(points[0]);
    for (local i = 1; i < points.len(); i += 1) {
        local point = points[i];
        local score = ::PBench.Entity.PointDistanceSquared(point, context.eye);
        local insertAt = ordered.len();
        for (local j = 1; j < ordered.len(); j += 1) {
            local otherScore = ::PBench.Entity.PointDistanceSquared(
                ordered[j],
                context.eye);
            if (score < otherScore) {
                insertAt = j;
                break;
            }
        }
        ordered.insert(insertAt, point);
    }
    return ordered;
};

::PBench.Entity.GetTrackedPortalEntity <- function(color) {
    if (!("Portal" in ::PBench)
        || !("State" in ::PBench.Portal)
        || !("by_color" in ::PBench.Portal.State)
        || !(color in ::PBench.Portal.State.by_color)) {
        return null;
    }
    local info = ::PBench.Portal.State.by_color[color];
    if (info.presence != true || !("ent" in info)) {
        return null;
    }
    try {
        if (info.ent != null && info.ent.IsValid()) {
            return info.ent;
        }
    }
    catch (e) {
    }
    return null;
};

::PBench.Entity.GetTrackedPcapPortal <- function(color) {
    local portal = ::PBench.Entity.GetTrackedPortalEntity(color);
    if (portal == null) {
        return null;
    }
    try {
        local pcapPortal = entLib.FromEntity(portal);
        if (pcapPortal == null
            || !pcapPortal.IsValid()
            || pcapPortal.IsTraceIgnored()
            || pcapPortal.GetHealth() == 9999) {
            return null;
        }
        return pcapPortal;
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.BuildTrackedPortalContext <- function() {
    if (!::PBench.Entity.IsPCapturePortalTraceAvailable()) {
        return null;
    }
    local blue = ::PBench.Entity.GetTrackedPcapPortal(1);
    local orange = ::PBench.Entity.GetTrackedPcapPortal(2);
    if (blue == null || orange == null) {
        return null;
    }
    return {
        pairs = [
            { entry = blue, exit = orange },
            { entry = orange, exit = blue }
        ]
    };
};

::PBench.Entity.IsPointVisibleThroughPortalWithContext <- function(
    point,
    visibilityContext,
    portalContext) {
    if (point == null || visibilityContext == null || portalContext == null) {
        return false;
    }
    local traceContext = ::PBench.Entity.TraceContextForVisibility(visibilityContext);
    foreach (pair in portalContext.pairs) {
        local virtualPoint = ::PBench.Entity.PortalVirtualPoint(
            point,
            pair.entry,
            pair.exit);
        if (!::PBench.Entity.IsPointInVisibilityContext(
            virtualPoint,
            visibilityContext)) {
            continue;
        }
        local entryHit = ::PBench.Entity.TransparentTraceToPortal(
            visibilityContext.eye,
            virtualPoint,
            visibilityContext.player,
            pair.entry,
            visibilityContext.trace_tolerance, 8, traceContext);
        if (entryHit == null) {
            continue;
        }
        local exitStart = ::PBench.Entity.PortalTransformPoint(
            entryHit,
            pair.entry,
            pair.exit) + pair.exit.GetForwardVector() * 7.0;
        if (::PBench.Entity.TransparentTraceClear(
            exitStart,
            point,
            null,
            visibilityContext.trace_tolerance, 8, traceContext)) {
            return true;
        }
    }
    return false;
};

::PBench.Entity.ArePointsVisibleWithContext <- function(
    points,
    visibilityContext,
    portalContext = null) {
    if (visibilityContext == null) {
        return false;
    }
    local traceContext = ::PBench.Entity.TraceContextForVisibility(visibilityContext);
    local ordered = ::PBench.Entity.OrderVisibilityPoints(
        points,
        visibilityContext);

    // Complete the cheap frustum and direct line-of-sight phase before any
    // portal coordinate transforms or portal traces are attempted.
    foreach (point in ordered) {
        if (!::PBench.Entity.IsPointInVisibilityContext(
            point,
            visibilityContext)) {
            continue;
        }
        if (::PBench.Entity.TransparentTraceClear(
            visibilityContext.eye,
            point,
            visibilityContext.player,
            visibilityContext.trace_tolerance, 8, traceContext)) {
            return true;
        }
    }

    if (portalContext == null) {
        return false;
    }
    foreach (point in ordered) {
        if (::PBench.Entity.IsPointVisibleThroughPortalWithContext(
            point,
            visibilityContext,
            portalContext)) {
            return true;
        }
    }
    return false;
};

::PBench.Entity.IsEntityVisibleWithContext <- function(
    ent,
    visibilityContext,
    portalContext = null) {
    if (ent == null) {
        return false;
    }
    return ::PBench.Entity.ArePointsVisibleWithContext(
        ::PBench.Entity.GetVisibilitySamplePoints(ent),
        visibilityContext,
        portalContext);
};

::PBench.Entity.IsWorldPointInPlayerFrustum <- function(
    x,
    y,
    z,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    return ::PBench.Entity.IsPointInPlayerFrustum(
        Vector(x, y, z),
        fovDegrees,
        maxDistance,
        null,
        aspectRatio);
};

::PBench.Entity.IsWorldPointVisibleToPlayer <- function(
    x,
    y,
    z,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    return ::PBench.Entity.IsPointVisibleToPlayer(
        Vector(x, y, z),
        fovDegrees,
        maxDistance,
        traceTolerance,
        null,
        aspectRatio);
};

::PBench.Entity.PrintIsWorldPointInPlayerFrustum <- function(
    x,
    y,
    z,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    printl(::PBench.Entity.IsWorldPointInPlayerFrustum(
        x,
        y,
        z,
        fovDegrees,
        maxDistance,
        aspectRatio));
};

::PBench.Entity.PrintIsWorldPointVisibleToPlayer <- function(
    x,
    y,
    z,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    printl(::PBench.Entity.IsWorldPointVisibleToPlayer(
        x,
        y,
        z,
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio));
};

::PBench.Entity.PrintWorldPointFrustumDebug <- function(
    x,
    y,
    z,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    local point = Vector(x, y, z);
    local playerEnt = ::PBench.Player.Get();
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local basis = ::PBench.PlayerView.GetBasis(playerEnt);

    if (playerEnt == null || eye == null || basis == null) {
        printl("PBench frustum debug: missing player/eye/basis"
            + " player=" + (playerEnt != null)
            + " eye=" + (eye != null)
            + " basis=" + (basis != null));
        return;
    }

    local diff = point - eye;
    local dist = ::PBench.Entity.VectorLength(diff);
    if (dist <= 0.001) {
        printl("PBench frustum debug: point is at eye");
        return;
    }

    local dir = diff * (1.0 / dist);
    local forwardAmount = basis.forward.Dot(dir);
    local halfHorizontalRad = ::PBench.Entity.DegToRad(fovDegrees) * 0.5;
    local halfHorizontalTan = sin(halfHorizontalRad) / cos(halfHorizontalRad);
    local halfVerticalTan = halfHorizontalTan / aspectRatio;
    local halfVerticalRad = atan(halfVerticalTan);
    local horizontalAngle = 999999.0;
    local verticalAngle = 999999.0;
    local horizontal = 999999.0;
    local vertical = 999999.0;

    if (forwardAmount > 0.001) {
        horizontal = basis.right.Dot(dir) / forwardAmount;
        vertical = basis.up.Dot(dir) / forwardAmount;
        horizontalAngle = ::PBench.Entity.RadToDeg(atan(horizontal));
        verticalAngle = ::PBench.Entity.RadToDeg(atan(vertical));
    }

    printl("PBench frustum debug:"
        + " point=" + ::PBench.Entity.VectorStr(point)
        + " eye=" + ::PBench.Entity.VectorStr(eye)
        + " dist=" + dist
        + " forwardAmount=" + forwardAmount
        + " horizontalAngleDeg=" + horizontalAngle
        + " horizontalLimitDeg=" + ::PBench.Entity.RadToDeg(halfHorizontalRad)
        + " verticalAngleDeg=" + verticalAngle
        + " verticalLimitDeg=" + ::PBench.Entity.RadToDeg(halfVerticalRad)
        + " horizontalTan=" + horizontal
        + " horizontalTanLimit=" + halfHorizontalTan
        + " verticalTan=" + vertical
        + " verticalTanLimit=" + halfVerticalTan
        + " inFrustum=" + ::PBench.Entity.IsWorldPointInPlayerFrustum(
            x,
            y,
            z,
            fovDegrees,
            maxDistance,
            aspectRatio));
};

::PBench.Visibility.PrintPlayerViewDebug <- function() {
    local playerEnt = ::PBench.Player.Get();
    if (playerEnt == null) {
        printl("PBench player view debug: missing player");
        return;
    }

    local origin = ::PBench.Entity.GetOrigin(playerEnt);
    local view = ::PBench.PlayerView.GetSnapshot(playerEnt);
    local eyes = view == null ? null : view.eyes;
    local eye = ::PBench.PlayerView.GetEyePosition(playerEnt);
    local angles = view == null ? null : view.angles;
    local basis = ::PBench.PlayerView.BasisFromEyes(eyes);

    printl("PBench player view debug:"
        + " classname=" + ::PBench.Entity.GetClassname(playerEnt)
        + " name=" + ::PBench.Entity.GetName(playerEnt)
        + " origin=" + ::PBench.Entity.VectorStr(origin)
        + " eye=" + ::PBench.Entity.VectorStr(eye)
        + " view_ready=" + (eyes != null)
        + " eyes_angles=" + ::PBench.Entity.VectorStr(angles));

    if (basis == null) {
        printl("PBench player view debug: missing basis");
        return;
    }

    printl("PBench player view basis:"
        + " forward=" + ::PBench.Entity.VectorStr(basis.forward)
        + " right=" + ::PBench.Entity.VectorStr(basis.right)
        + " up=" + ::PBench.Entity.VectorStr(basis.up));
};

::PBench.Entity.IsEntityInPlayerFrustum <- function(
    ent,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    if (ent == null) {
        return false;
    }

    local playerEnt = ::PBench.Player.Get();
    if (playerEnt == null) {
        return false;
    }

    foreach (point in ::PBench.Entity.GetVisibilitySamplePoints(ent)) {
        if (::PBench.Entity.IsPointInPlayerFrustum(
            point,
            fovDegrees,
            maxDistance,
            playerEnt,
            aspectRatio)) {
            return true;
        }
    }

    return false;
};

::PBench.Entity.IsEntityInPlayerFrustumByName <- function(
    targetname,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    local ent = Entities.FindByName(null, targetname);
    return ::PBench.Entity.IsEntityInPlayerFrustum(
        ent,
        fovDegrees,
        maxDistance,
        aspectRatio);
};

::PBench.Entity.PrintIsEntityInPlayerFrustum <- function(
    ent,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    printl(::PBench.Entity.IsEntityInPlayerFrustum(
        ent,
        fovDegrees,
        maxDistance,
        aspectRatio));
};

::PBench.Entity.PrintIsEntityInPlayerFrustumByName <- function(
    targetname,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    aspectRatio = ::PBench.Entity.AspectRatio) {
    printl(::PBench.Entity.IsEntityInPlayerFrustumByName(
        targetname,
        fovDegrees,
        maxDistance,
        aspectRatio));
};

::PBench.Entity.IsEntityVisibleToPlayer <- function(
    ent,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    supportPortal = true) {
    local context = ::PBench.Entity.BuildVisibilityContext(
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio);
    if (context == null) {
        return false;
    }
    local portalContext = supportPortal
        ? ::PBench.Entity.BuildTrackedPortalContext()
        : null;
    return ::PBench.Entity.IsEntityVisibleWithContext(
        ent,
        context,
        portalContext);
};

::PBench.Entity.IsEntityVisibleToPlayerByName <- function(
    targetname,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    supportPortal = true) {
    local ent = Entities.FindByName(null, targetname);
    return ::PBench.Entity.IsEntityVisibleToPlayer(
        ent,
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio,
        supportPortal);
};


::PBench.Entity.PrintIsEntityVisibleToPlayer <- function(
    ent,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    supportPortal = true) {
    printl(::PBench.Entity.IsEntityVisibleToPlayer(
        ent,
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio,
        supportPortal));
};

::PBench.Entity.PrintIsEntityVisibleToPlayerByName <- function(
    targetname,
    fovDegrees = ::PBench.Entity.actual_hfov,
    maxDistance = 4096.0,
    traceTolerance = 24.0,
    aspectRatio = ::PBench.Entity.AspectRatio,
    supportPortal = true) {
    printl(::PBench.Entity.IsEntityVisibleToPlayerByName(
        targetname,
        fovDegrees,
        maxDistance,
        traceTolerance,
        aspectRatio,
        supportPortal));
};

::PBench.VisibilityLoaded <- true;

printl("********** PBench Visibility **********");
