printl("********** PBench Entity **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("CoreLoaded" in ::PBench)) {
    printl("PBench warning: load pbench/core before pbench/lib/source_entity.");
}

if (!("Entity" in ::PBench)) {
    ::PBench.Entity <- {};
}

::PBench.Entity.GetName <- function(ent) {
    try {
        return ent.GetName();
    }
    catch (e) {
        return "";
    }
};

::PBench.Entity.GetClassname <- function(ent) {
    try {
        return ent.GetClassname();
    }
    catch (e) {
        return "";
    }
};

::PBench.Entity.GetModelName <- function(ent) {
    try {
        return ent.GetModelName();
    }
    catch (e) {
        return "";
    }
};

::PBench.Entity.GetOrigin <- function(ent) {
    try {
        return ent.GetOrigin();
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.GetAngles <- function(ent) {
    try {
        return ent.GetAngles();
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.GetBoundingMins <- function(ent) {
    try {
        return ent.GetBoundingMins();
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.GetBoundingMaxs <- function(ent) {
    try {
        return ent.GetBoundingMaxs();
    }
    catch (e) {
        return null;
    }
};

::PBench.Entity.GetIndex <- function(ent) {
    try {
        return ent.entindex();
    }
    catch (e) {
        try {
            return ent.GetEntityIndex();
        }
        catch (e2) {
            return -1;
        }
    }
};

::PBench.Entity.VectorStr <- function(vec) {
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

// Puzzle-maker glass and grate panes share the func_clip_vphysics classname
// with gel-dropper pipes and none of them carry a targetname; only the local
// shape separates them. A clip matches a profile when every local edge,
// sorted ascending, stays within ClipShapeTolerance of the profile's expected
// edge, so new clip shapes join as table rows: panes are [6, 130, 130] while
// dropper clips are chunky [82, 122, 122] and match no row. The budget is
// tight on purpose: the thin axis is the discriminator, and puzzle-maker
// panes are exact brushes — lookalike clips (e.g. around flip panels) are
// cell-wide but visibly thicker and must stay unmatched.
::PBench.Entity.ClipShapeTolerance <- 2.0;
::PBench.Entity.ClipShapeProfiles <- [
    { name = "barrier", extents = [6.0, 130.0, 130.0] }
];

::PBench.Entity.MatchClipShape <- function(ent) {
    local mins = ::PBench.Entity.GetBoundingMins(ent);
    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    if (mins == null || maxs == null) {
        return null;
    }
    local a = maxs.x - mins.x;
    local b = maxs.y - mins.y;
    local c = maxs.z - mins.z;
    if (a > b) { local t = a; a = b; b = t; }
    if (b > c) { local t = b; b = c; c = t; }
    if (a > b) { local t = a; a = b; b = t; }
    foreach (profile in ::PBench.Entity.ClipShapeProfiles) {
        local matched = a > profile.extents[0] - ::PBench.Entity.ClipShapeTolerance
            && a < profile.extents[0] + ::PBench.Entity.ClipShapeTolerance
            && b > profile.extents[1] - ::PBench.Entity.ClipShapeTolerance
            && b < profile.extents[1] + ::PBench.Entity.ClipShapeTolerance
            && c > profile.extents[2] - ::PBench.Entity.ClipShapeTolerance
            && c < profile.extents[2] + ::PBench.Entity.ClipShapeTolerance;
        if (matched) return profile.name;
    }
    return null;
};

::PBench.Entity.GuessKind <- function(ent) {
    local classname = ::PBench.Entity.GetClassname(ent);
    local name = ::PBench.Entity.GetName(ent);
    local model = ::PBench.Entity.GetModelName(ent);

    if (classname == "prop_weighted_cube") {
        return "cube";
    }
    if (classname == "prop_monster_box") {
        return "monster_box";
    }
    if (classname == "npc_portal_turret_floor") {
        return "turret";
    }
    if (classname == "prop_floor_button"
        || classname == "prop_floor_cube_button"
        || classname == "prop_floor_ball_button") {
        return "button";
    }
    if (classname == "prop_button") {
        return "pedestal";
    }
    if (classname == "prop_laser_catcher") {
        return "laser_catcher";
    }
    if (classname == "prop_laser_relay") {
        return "laser_relay";
    }
    if (classname == "trigger_portal_cleanser") {
        return "fizzler";
    }
    if (classname == "prop_testchamber_door") {
        return "door";
    }
    // Puzzle-maker stairs are func_door brushes; the targetname prefix keeps
    // unrelated func_doors out of the stair kind.
    if (classname == "func_door" && name.find("stairs") == 0) {
        return "stair";
    }
    if (classname == "func_clip_vphysics") {
        local shape = ::PBench.Entity.MatchClipShape(ent);
        if (shape != null) return shape;
        return "gel_dropper";
    }
    if (classname == "prop_portal") {
        return "portal";
    }
    if (::PBench.Util.StringContains(name, "portal")
        || ::PBench.Util.StringContains(model, "portal")) {
        return "portal";
    }
    if (::PBench.Util.StringContains(name, "laser")
        || ::PBench.Util.StringContains(model, "laser")) {
        return "laser";
    }
    if (::PBench.Util.StringContains(name, "relay")
        || ::PBench.Util.StringContains(model, "relay")) {
        return "relay";
    }
    if (::PBench.Util.StringContains(name, "catcher")
        || ::PBench.Util.StringContains(model, "catcher")) {
        return "catcher";
    }

    return "unknown";
};

::PBench.Entity.ToJson <- function(ent) {
    if (ent == null) {
        return "{\"hit\":false}";
    }

    local origin = ::PBench.Entity.GetOrigin(ent);
    local mins = ::PBench.Entity.GetBoundingMins(ent);
    local maxs = ::PBench.Entity.GetBoundingMaxs(ent);
    local absMins = null;
    local absMaxs = null;
    local forward = null;
    local left = null;
    local up = null;

    if (origin != null && mins != null) {
        absMins = origin + mins;
    }
    if (origin != null && maxs != null) {
        absMaxs = origin + maxs;
    }
    try {
        forward = ent.GetForwardVector();
    }
    catch (e) {
    }
    try {
        left = ent.GetLeftVector();
    }
    catch (e) {
    }
    try {
        up = ent.GetUpVector();
    }
    catch (e) {
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"kind\":"
        + ::PBench.Json.String(::PBench.Entity.GuessKind(ent));
    json += ",\"name\":"
        + ::PBench.Json.String(::PBench.Entity.GetName(ent));
    json += ",\"classname\":"
        + ::PBench.Json.String(::PBench.Entity.GetClassname(ent));
    json += ",\"model\":"
        + ::PBench.Json.String(::PBench.Entity.GetModelName(ent));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(ent);
    json += ",\"origin\":" + ::PBench.Json.Vector(origin);
    json += ",\"angles\":" + ::PBench.Json.Vector(::PBench.Entity.GetAngles(ent));
    json += ",\"forward\":" + ::PBench.Json.Vector(forward);
    json += ",\"left\":" + ::PBench.Json.Vector(left);
    json += ",\"up\":" + ::PBench.Json.Vector(up);
    json += ",\"bbox_mins\":" + ::PBench.Json.Vector(mins);
    json += ",\"bbox_maxs\":" + ::PBench.Json.Vector(maxs);
    json += ",\"bbox_abs_mins\":" + ::PBench.Json.Vector(absMins);
    json += ",\"bbox_abs_maxs\":" + ::PBench.Json.Vector(absMaxs);
    json += "}";
    return json;
};

::PBench.Entity.ToCompactJson <- function(ent) {
    if (ent == null) {
        return "{\"hit\":false}";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"kind\":" + ::PBench.Json.String(::PBench.Entity.GuessKind(ent));
    json += ",\"name\":" + ::PBench.Json.String(::PBench.Entity.GetName(ent));
    json += ",\"classname\":" + ::PBench.Json.String(::PBench.Entity.GetClassname(ent));
    json += ",\"entity_index\":" + ::PBench.Entity.GetIndex(ent);
    json += ",\"origin\":" + ::PBench.Json.Vector(::PBench.Entity.GetOrigin(ent));
    json += "}";
    return json;
};

::PBench.Entity.VectorLength <- function(vec) {
    if (vec == null) {
        return 0.0;
    }
    return sqrt(vec.Dot(vec));
};

::PBench.Entity.Abs <- function(value) {
    if (value < 0) {
        return -value;
    }
    return value;
};

::PBench.Entity.DegToRad <- function(degrees) {
    return degrees * 3.141592653589793 / 180.0;
};

::PBench.Entity.RadToDeg <- function(radians) {
    return radians * 180.0 / 3.141592653589793;
};

::PBench.Entity.OnSeen <- function(id, ent = null, spec = null) {
    if (!("Seen" in ::PBench)) {
        return false;
    }
    return ::PBench.Seen.Mark(id);
};

::PBench.EntityLoaded <- true;

printl("********** PBench Entity **********");
