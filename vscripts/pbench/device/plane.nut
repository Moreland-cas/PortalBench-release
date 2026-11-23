printl("********** PBench Plane **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Plane" in ::PBench)) {
    ::PBench.Plane <- {};
}
else {
    ::PBench.Plane = {};
}

::PBench.Plane.Items <- {};
::PBench.Plane.Predicate <- {};
::PBench.Plane.PortalTouching <- {};
::PBench.Plane.PortalsByPlane <- {};
::PBench.Plane.DefaultThickness <- 8.0;
::PBench.Plane.EntityDefaults <- {
    portal_on = false
};
::PBench.Plane.EntityStates <- {};

::PBench.Plane.EnsureEntityState <- function(targetname, classname = "pbench_plane", category = "") {
    return ::PBench.Device.EnsureEntityState(::PBench.Plane, targetname, classname, category);
};

::PBench.Plane.SetEntityValue <- function(targetname, key, value, classname = "pbench_plane") {
    return ::PBench.Device.SetEntityValue(::PBench.Plane, targetname, key, value, classname);
};

::PBench.Plane.BoolStr <- function(value) {
    if (value) return "true";
    return "false";
};

::PBench.Plane.Dot <- function(a, b) {
    if (a == null || b == null) {
        return 0.0;
    }
    return a.Dot(b);
};

::PBench.Plane.Cross <- function(a, b) {
    return Vector(
        a.y * b.z - a.z * b.y,
        a.z * b.x - a.x * b.z,
        a.x * b.y - a.y * b.x);
};

::PBench.Plane.Length <- function(v) {
    if (v == null) {
        return 0.0;
    }
    return sqrt(v.Dot(v));
};

::PBench.Plane.Normalize <- function(v) {
    local len = ::PBench.Plane.Length(v);
    if (len <= 0.001) {
        return Vector(0, 0, 1);
    }
    return v * (1.0 / len);
};

::PBench.Plane.Project <- function(v, axis) {
    local len2 = ::PBench.Plane.Dot(axis, axis);
    if (len2 <= 0.001) {
        return Vector(0, 0, 0);
    }
    return axis * (::PBench.Plane.Dot(v, axis) / len2);
};

::PBench.Plane.ScaleToLength <- function(v, targetLen, fallback) {
    local len = ::PBench.Plane.Length(v);
    if (len <= 0.001 || targetLen <= 0.001) {
        return fallback;
    }
    return v * (targetLen / len);
};

::PBench.Plane.OrthogonalizeBasis <- function(u, v) {
    local uLen = ::PBench.Plane.Length(u);
    local vLen = ::PBench.Plane.Length(v);

    local u2 = ::PBench.Plane.ScaleToLength(u, uLen, u);
    local v2 = v - ::PBench.Plane.Project(v, u2);
    v2 = ::PBench.Plane.ScaleToLength(v2, vLen, v);

    return {
        u = u2,
        v = v2
    };
};

::PBench.Plane.Abs <- function(value) {
    if (value < 0) {
        return -value;
    }
    return value;
};

::PBench.Plane.RadToDeg <- function(radians) {
    return radians * 180.0 / 3.141592653589793;
};

::PBench.Plane.VectorToAngles <- function(forward, up) {
    forward = ::PBench.Plane.Normalize(forward);
    up = ::PBench.Plane.Normalize(up);

    local xy = sqrt(forward.x * forward.x + forward.y * forward.y);
    local pitch = ::PBench.Plane.RadToDeg(atan2(-forward.z, xy));
    local yaw = ::PBench.Plane.RadToDeg(atan2(forward.y, forward.x));

    local sp = sin(pitch * 3.141592653589793 / 180.0);
    local cp = cos(pitch * 3.141592653589793 / 180.0);
    local sy = sin(yaw * 3.141592653589793 / 180.0);
    local cy = cos(yaw * 3.141592653589793 / 180.0);

    local right0 = Vector(sy, -cy, 0);
    local up0 = Vector(sp * cy, sp * sy, cp);
    local roll = ::PBench.Plane.RadToDeg(atan2(
        ::PBench.Plane.Dot(up, right0),
        ::PBench.Plane.Dot(up, up0)));

    return Vector(pitch, yaw, roll);
};

::PBench.Plane.Register <- function(
    id,
    corner,
    u_corner,
    v_corner,
    thickness = ::PBench.Plane.DefaultThickness,
    debug = false) {
    local u = u_corner - corner;
    local v = v_corner - corner;
    local basis = ::PBench.Plane.OrthogonalizeBasis(u, v);
    u = basis.u;
    v = basis.v;
    u_corner = corner + u;
    v_corner = corner + v;
    local normal = ::PBench.Plane.Normalize(::PBench.Plane.Cross(u, v));
    local uLen = ::PBench.Plane.Length(u);
    local vLen = ::PBench.Plane.Length(v);
    local origin = corner + (u + v) * 0.5;
    local size = Vector(uLen * 0.5, vLen * 0.5, thickness * 0.5);
    local angles = ::PBench.Plane.VectorToAngles(u, normal);

    ::PBench.Plane.Items.rawset(id, {
        id = id,
        corner = corner,
        u_corner = u_corner,
        v_corner = v_corner,
        u = u,
        v = v,
        normal = normal,
        u_len2 = ::PBench.Plane.Dot(u, u),
        v_len2 = ::PBench.Plane.Dot(v, v),
        thickness = thickness,
        origin = origin,
        size = size,
        angles = angles,
        debug = debug
    });

    if (debug) {
        printl("PBench plane debug: registered id=" + id
            + " origin=" + ::PBench.Entity.VectorStr(origin)
            + " size=" + ::PBench.Entity.VectorStr(size)
            + " angles=" + ::PBench.Entity.VectorStr(angles));
    }
};

::PBench.Plane.Has <- function(id) {
    return id in ::PBench.Plane.Items;
};

::PBench.Plane.OnSeen <- function(id, ent = null, spec = null) {
    if (!("Seen" in ::PBench)) {
        return false;
    }
    return ::PBench.Seen.Mark(id);
};

::PBench.Plane.VisibilityPoints <- function(id) {
    local points = [];
    if (!(id in ::PBench.Plane.Items)) {
        return points;
    }
    local plane = ::PBench.Plane.Items[id];
    points.append(plane.corner);
    points.append(plane.u_corner);
    points.append(plane.v_corner);
    points.append(plane.corner + plane.u + plane.v);
    return points;
};

::PBench.Plane.DistanceToPoint <- function(id, point) {
    if (!(id in ::PBench.Plane.Items) || point == null) {
        return null;
    }
    local plane = ::PBench.Plane.Items[id];
    return ::PBench.Plane.Dot(point - plane.corner, plane.normal);
};

::PBench.Plane.ProjectPoint <- function(id, point) {
    local dist = ::PBench.Plane.DistanceToPoint(id, point);
    if (dist == null) {
        return null;
    }
    local plane = ::PBench.Plane.Items[id];
    return point - plane.normal * dist;
};

::PBench.Plane.PointUv <- function(id, point) {
    if (!(id in ::PBench.Plane.Items) || point == null) {
        return null;
    }
    local plane = ::PBench.Plane.Items[id];
    local rel = point - plane.corner;
    local uCoord = 0.0;
    local vCoord = 0.0;
    if (plane.u_len2 > 0.001) {
        uCoord = ::PBench.Plane.Dot(rel, plane.u) / plane.u_len2;
    }
    if (plane.v_len2 > 0.001) {
        vCoord = ::PBench.Plane.Dot(rel, plane.v) / plane.v_len2;
    }
    return {
        u = uCoord,
        v = vCoord
    };
};

::PBench.Plane.IsPointOnRect <- function(
    id,
    point,
    tolerance = ::PBench.Plane.DefaultThickness) {
    if (!(id in ::PBench.Plane.Items) || point == null) {
        return false;
    }

    local dist = ::PBench.Plane.DistanceToPoint(id, point);
    if (dist == null || ::PBench.Plane.Abs(dist) > tolerance) {
        return false;
    }

    local projected = ::PBench.Plane.ProjectPoint(id, point);
    local uv = ::PBench.Plane.PointUv(id, projected);
    if (uv == null) {
        return false;
    }

    return uv.u >= 0.0 && uv.u <= 1.0 && uv.v >= 0.0 && uv.v <= 1.0;
};

::PBench.Plane.IsEntityOnRect <- function(
    id,
    ent,
    tolerance = ::PBench.Plane.DefaultThickness) {
    if (ent == null || !("Entity" in ::PBench)) {
        return false;
    }
    return ::PBench.Plane.IsPointOnRect(
        id,
        ::PBench.Entity.GetOrigin(ent),
        tolerance);
};

::PBench.Plane.IsPlayerTouching <- function(
    id,
    tolerance = ::PBench.Plane.DefaultThickness) {
    if (!("Entity" in ::PBench)) {
        return false;
    }
    local playerEnt = ::PBench.Player.Get();
    return ::PBench.Plane.IsEntityOnRect(id, playerEnt, tolerance);
};

::PBench.Plane.HasPortalOn <- function(id) {
    if (!("Portal" in ::PBench) || !("State" in ::PBench.Portal)) {
        return false;
    }
    foreach (color, portalInfo in ::PBench.Portal.State.by_color) {
        if (portalInfo.presence != true
            || !("planes" in portalInfo)) {
            continue;
        }
        foreach (planeId in portalInfo.planes) {
            if (planeId == id) {
                return true;
            }
        }
    }
    return false;
};

::PBench.Plane.Predicate.HasPortalOn <- function(planeName) {
    return ::PBench.Plane.HasPortalOn(planeName);
};

::PBench.Plane.Predicate.PlayerOn <- function(planeName) {
    return ::PBench.Plane.IsPlayerTouching(planeName);
};

::PBench.Plane.Predicate.EntityOn <- function(entityName, planeName) {
    local ent = null;
    try {
        ent = Entities.FindByName(null, entityName);
    }
    catch (e) {
        ent = null;
    }
    return ::PBench.Plane.IsEntityOnRect(planeName, ent);
};

::PBench.Plane.FindPlanesForPoint <- function(
    point,
    tolerance = ::PBench.Plane.DefaultThickness) {
    local result = [];
    if (point == null) {
        return result;
    }
    foreach (id, item in ::PBench.Plane.Items) {
        if (::PBench.Plane.IsPointOnRect(id, point, tolerance)) {
            result.push(id);
        }
    }
    return result;
};

::PBench.Plane.RefreshPlaneStatesFromPortal <- function(portalState) {
    foreach (id, item in ::PBench.Plane.Items) {
        ::PBench.Plane.PortalTouching.rawset(id, false);
        ::PBench.Plane.PortalsByPlane.rawset(id, []);
        ::PBench.Plane.SetEntityValue(id, "portal_on", false, "pbench_plane");
    }

    if (portalState != null
        && typeof portalState == "table"
        && "by_color" in portalState) {
        foreach (color, portalInfo in portalState.by_color) {
            if (portalInfo.presence != true
                || !("planes" in portalInfo)) {
                continue;
            }
            foreach (planeId in portalInfo.planes) {
                if (!(planeId in ::PBench.Plane.Items)) {
                    continue;
                }
                ::PBench.Plane.PortalTouching.rawset(planeId, true);
                if (!(planeId in ::PBench.Plane.PortalsByPlane)) {
                    ::PBench.Plane.PortalsByPlane.rawset(planeId, []);
                }
                ::PBench.Plane.PortalsByPlane[planeId].push(portalInfo);
                ::PBench.Plane.SetEntityValue(
                    planeId,
                    "portal_on",
                    true,
                    "pbench_plane");
            }
        }
    }

    return true;
};

printl("PBench plane loaded.");
printl("********** PBench Plane **********");
