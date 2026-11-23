printl("********** PBench Volume **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Volume" in ::PBench)) {
    ::PBench.Volume <- {};
}
else {
    ::PBench.Volume = {};
}

::PBench.Volume.Items <- {};
::PBench.Volume.Inside <- {};
::PBench.Volume.Predicate <- {};
::PBench.Volume.DebugEvents <- false;

::PBench.Volume.Now <- function() {
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.Volume.Dot <- function(a, b) {
    if (a == null || b == null) {
        return 0.0;
    }
    return a.Dot(b);
};

::PBench.Volume.Cross <- function(a, b) {
    return Vector(
        a.y * b.z - a.z * b.y,
        a.z * b.x - a.x * b.z,
        a.x * b.y - a.y * b.x);
};

::PBench.Volume.Length <- function(v) {
    if (v == null) {
        return 0.0;
    }
    return sqrt(v.Dot(v));
};

::PBench.Volume.Project <- function(v, axis) {
    local len2 = ::PBench.Volume.Dot(axis, axis);
    if (len2 <= 0.001) {
        return Vector(0, 0, 0);
    }
    return axis * (::PBench.Volume.Dot(v, axis) / len2);
};

::PBench.Volume.ScaleToLength <- function(v, targetLen, fallback) {
    local len = ::PBench.Volume.Length(v);
    if (len <= 0.001 || targetLen <= 0.001) {
        return fallback;
    }
    return v * (targetLen / len);
};

::PBench.Volume.OrthogonalizeBasis <- function(a, b, c) {
    local aLen = ::PBench.Volume.Length(a);
    local bLen = ::PBench.Volume.Length(b);
    local cLen = ::PBench.Volume.Length(c);

    local a2 = a;
    local b2 = b - ::PBench.Volume.Project(b, a2);
    b2 = ::PBench.Volume.ScaleToLength(b2, bLen, b);

    local c2 = c - ::PBench.Volume.Project(c, a2) - ::PBench.Volume.Project(c, b2);
    c2 = ::PBench.Volume.ScaleToLength(c2, cLen, c);

    return {
        a = ::PBench.Volume.ScaleToLength(a2, aLen, a),
        b = b2,
        c = c2
    };
};

::PBench.Volume.Register <- function(id, corner, u_corner, v_corner, w_corner, debug = false) {
    local a = u_corner - corner;
    local b = v_corner - corner;
    local c = w_corner - corner;
    local basis = ::PBench.Volume.OrthogonalizeBasis(a, b, c);
    a = basis.a;
    b = basis.b;
    c = basis.c;
    u_corner = corner + a;
    v_corner = corner + b;
    w_corner = corner + c;
    local bc = ::PBench.Volume.Cross(b, c);
    local denom = ::PBench.Volume.Dot(a, bc);
    local coordinateBasis = null;
    if (denom <= -0.001 || denom >= 0.001) {
        local inverse = 1.0 / denom;
        coordinateBasis = {
            u = bc * inverse,
            v = ::PBench.Volume.Cross(c, a) * inverse,
            w = ::PBench.Volume.Cross(a, b) * inverse
        };
    }

    ::PBench.Volume.Items.rawset(id, {
        id = id,
        corner = corner,
        u_corner = u_corner,
        v_corner = v_corner,
        w_corner = w_corner,
        a = a,
        b = b,
        c = c,
        denom = denom,
        coordinate_basis = coordinateBasis,
        debug = debug
    });
    ::PBench.Volume.Inside.rawset(id, false);

    if (debug) {
        printl("PBench volume debug: registered id=" + id);
    }
};

::PBench.Volume.Has <- function(id) {
    return id in ::PBench.Volume.Items;
};

::PBench.Volume.OnSeen <- function(id, ent = null, spec = null) {
    if (!("Seen" in ::PBench)) {
        return false;
    }
    return ::PBench.Seen.Mark(id);
};

::PBench.Volume.VisibilityPoints <- function(id) {
    local points = [];
    if (!(id in ::PBench.Volume.Items)) {
        return points;
    }
    local volume = ::PBench.Volume.Items[id];
    local corner = volume.corner;
    local a = volume.a;
    local b = volume.b;
    local c = volume.c;
    points.append(corner);
    points.append(corner + a);
    points.append(corner + b);
    points.append(corner + c);
    points.append(corner + a + b);
    points.append(corner + a + c);
    points.append(corner + b + c);
    points.append(corner + a + b + c);
    return points;
};

::PBench.Volume.PointCoords <- function(id, point) {
    if (!(id in ::PBench.Volume.Items) || point == null) {
        return null;
    }

    local volume = ::PBench.Volume.Items[id];
    if (volume.coordinate_basis == null) {
        return null;
    }

    local rel = point - volume.corner;
    return {
        u = ::PBench.Volume.Dot(rel, volume.coordinate_basis.u),
        v = ::PBench.Volume.Dot(rel, volume.coordinate_basis.v),
        w = ::PBench.Volume.Dot(rel, volume.coordinate_basis.w)
    };
};

::PBench.Volume.IsPointInside <- function(id, point) {
    local coords = ::PBench.Volume.PointCoords(id, point);
    if (coords == null) {
        return false;
    }
    return coords.u >= 0.0 && coords.u <= 1.0
        && coords.v >= 0.0 && coords.v <= 1.0
        && coords.w >= 0.0 && coords.w <= 1.0;
};

::PBench.Volume.GetEntityCenter <- function(ent) {
    if (ent == null || !("Entity" in ::PBench)) {
        return null;
    }

    local origin = ::PBench.Entity.GetOrigin(ent);
    local mins = ::PBench.Entity.GetBoundingMins(ent);
    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    if (origin == null || mins == null || maxs == null) {
        return origin;
    }
    return origin + (mins + maxs) * 0.5;
};

::PBench.Volume.IsEntityInside <- function(id, ent) {
    if (ent == null || !("Entity" in ::PBench)) {
        return false;
    }
    return ::PBench.Volume.IsPointInside(id, ::PBench.Volume.GetEntityCenter(ent));
};

::PBench.Volume.IsPlayerInside <- function(id) {
    if (!("Entity" in ::PBench)) {
        return false;
    }
    local playerEnt = ::PBench.Player.Get();
    return ::PBench.Volume.IsEntityInside(id, playerEnt);
};

::PBench.Volume.StoreInside <- function(id, inside) {
    ::PBench.Volume.Inside.rawset(id, inside);
    if (id in ::PBench.Volume.Items
        && "debug" in ::PBench.Volume.Items[id]
        && ::PBench.Volume.Items[id].debug) {
        printl("PBench volume debug: state id=" + id
            + " inside=" + (inside ? "true" : "false")
            + " time=" + ::PBench.Volume.Now());
    }
    return inside;
};

::PBench.Volume.RefreshState <- function(id) {
    return ::PBench.Volume.StoreInside(id, ::PBench.Volume.IsPlayerInside(id));
};

::PBench.Volume.Tick <- function() {
    if (::PBench.Volume.Items.len() == 0) {
        return;
    }
    // All regions in this VM invocation observe the same player center.
    local center = null;
    if ("Entity" in ::PBench) {
        center = ::PBench.Volume.GetEntityCenter(::PBench.Player.Get());
    }
    foreach (id, item in ::PBench.Volume.Items) {
        ::PBench.Volume.StoreInside(id, ::PBench.Volume.IsPointInside(id, center));
    }
};

::PBench.Volume.ResetStates <- function() {
    ::PBench.Volume.Inside = {};
};

::PBench.Volume.Predicate.PlayerInside <- function(volumeName) {
    if (volumeName in ::PBench.Volume.Inside) {
        return ::PBench.Volume.Inside[volumeName];
    }
    return ::PBench.Volume.RefreshState(volumeName);
};

::PBench.Volume.Predicate.EntityInside <- function(volumeName, entityName) {
    if (entityName == null || entityName == "") {
        return false;
    }
    local ent = null;
    try {
        ent = Entities.FindByName(null, entityName);
    }
    catch (e) {
        ent = null;
    }
    return ::PBench.Volume.IsEntityInside(volumeName, ent);
};

printl("PBench volume loaded.");
printl("********** PBench Volume **********");
