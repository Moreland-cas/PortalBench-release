printl("********** PBench Portal **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Portal" in ::PBench)) {
    ::PBench.Portal <- {};
}
else {
    if ("CancelSnapshot" in ::PBench.Portal) ::PBench.Portal.CancelSnapshot();
    ::PBench.Portal = {};
}

::PBench.Portal.Output <- {};
::PBench.Portal.Classname <- "prop_portal";
// These are the stock Portal 2 models used by the player-created portals.
// Unlike the event-based ColorByEntityIndex cache below, the model is available
// synchronously for portals that existed before this script was loaded.
::PBench.Portal.BlueModelName <- "models/portals/portal1.mdl";
::PBench.Portal.OrangeModelName <- "models/portals/portal2.mdl";
::PBench.Portal.ColorByEntityIndex <- {};
::PBench.Portal.State <- {
    by_color = {},
    pair_linked = null,
    revision = 0,
    sampled_time = null
};

::PBench.Portal.Str <- function(value) {
    if ("Json" in ::PBench) {
        return ::PBench.Json.String(value);
    }
    return "\"" + value + "\"";
};

::PBench.Portal.BoolJson <- function(value) {
    if (value) {
        return "true";
    }
    return "false";
};

::PBench.Portal.GetEntityIndex <- function(ent) {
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
    }
    try {
        return ent.GetEntityIndex();
    }
    catch (e2) {
    }
    return -1;
};

::PBench.Portal.GetEntityClassname <- function(ent) {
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

::PBench.Portal.GetEntityModelName <- function(ent) {
    if (ent == null) {
        return "";
    }
    if ("Entity" in ::PBench && "GetModelName" in ::PBench.Entity) {
        return ::PBench.Entity.GetModelName(ent);
    }
    try {
        return ent.GetModelName();
    }
    catch (e) {
        return "";
    }
};

::PBench.Portal.GetColorFromModel <- function(portal) {
    if (portal == null
        || ::PBench.Portal.GetEntityClassname(portal)
            != ::PBench.Portal.Classname) {
        return null;
    }

    local modelName = ::PBench.Portal.GetEntityModelName(portal);
    if (modelName == ::PBench.Portal.BlueModelName) {
        return 1;
    }
    if (modelName == ::PBench.Portal.OrangeModelName) {
        return 2;
    }
    return null;
};

::PBench.Portal.VectorJson <- function(vec) {
    if ("Json" in ::PBench && "Vector" in ::PBench.Json) {
        return ::PBench.Json.Vector(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Portal.StringArrayJson <- function(values) {
    if (values == null) {
        return "[]";
    }
    local json = "[";
    for (local i = 0; i < values.len(); i += 1) {
        if (i > 0) {
            json += ",";
        }
        json += ::PBench.Portal.Str(values[i]);
    }
    json += "]";
    return json;
};

::PBench.Portal.IsUsableOrigin <- function(origin) {
    return origin != null
        && !(origin.x == 0 && origin.y == 0 && origin.z == 0);
};

// One VScript-owned snapshot serves observation, geometry and plane bookkeeping.
// Unknown link state is intentionally not replaced by an entity-presence guess.
::PBench.Portal.IsPairActive <- function() {
    return ::PBench.Portal.State.pair_linked;
};

// A negative detector answer suppresses a candidate. Its equivalence to an
// invisible residual entity must be verified with the live ghost regression.
// Unknown candidates remain visible as generic portal objects.
::PBench.Portal.IsRealPortal <- function(colorName) {
    local color = colorName == "blue" ? 1 : (colorName == "orange" ? 2 : null);
    if (color == null || !(color in ::PBench.Portal.State.by_color)) return false;
    return ::PBench.Portal.State.by_color[color].presence;
};

// Resolve a prop_portal entity's color name via its model, falling back to
// the placement-event cache for non-stock models.
::PBench.Portal.ColorNameForEntity <- function(ent, entityIndex) {
    local color = ::PBench.Portal.GetColorFromModel(ent);
    if (color == null
        && entityIndex != null && entityIndex >= 0
        && entityIndex in ::PBench.Portal.ColorByEntityIndex) {
        color = ::PBench.Portal.ColorByEntityIndex[entityIndex];
    }
    if (color == 1) {
        return "blue";
    }
    if (color == 2) {
        return "orange";
    }
    return null;
};

// Called on confirmed snapshot transitions or explicit fizzler clearing.
// "invalidated" is a detector-negative residual candidate; its exact visual
// semantics are covered by the live regression, not inferred from IsValid().
// One event per disappearance, per color; the engine offers no output of
// its own for this transition.
::PBench.Portal.PrintDisappearedEvent <- function(colorName, entityIndex, reason, previousInfo = null) {
    if (colorName != "blue" && colorName != "orange") {
        return;
    }
    local extra = "\"portal_color\":" + ::PBench.Portal.Str(colorName);
    extra += ",\"device\":\"portal\"";
    extra += ",\"trigger_entity\":\"\"";
    extra += ",\"trigger_entity_index\":"
        + (entityIndex == null ? -1 : entityIndex);
    extra += ",\"trigger_prop_class\":\"prop_portal\"";
    extra += ",\"trigger_function\":\"OnDisappeared\"";
    extra += ",\"disappear_reason\":" + ::PBench.Portal.Str(reason);
    local key = colorName == "blue" ? 1 : 2;
    if (previousInfo != null || key in ::PBench.Portal.State.by_color) {
        local info = previousInfo != null ? previousInfo : ::PBench.Portal.State.by_color[key];
        if ("instance_uid" in info && info.instance_uid != null
            && info.instance_uid != "") {
            extra += ",\"instance_uid\":"
                + ::PBench.Portal.Str(info.instance_uid);
        }
    }
    ::PBench.PrintEvent("event", extra);
};

::PBench.Portal.BuildPortalState <- function(portal) {
    if (portal == null) {
        return null;
    }
    local entityIndex = ::PBench.Portal.GetEntityIndex(portal);
    local origin = ::PBench.Portal.GetEntityOrigin(portal);
    if (entityIndex < 0 || !::PBench.Portal.IsUsableOrigin(origin)) {
        return null;
    }

    // Model-based detection is the authoritative synchronous path.  Preserve
    // the event cache as a fallback for non-stock portal models seen by ppmod.
    local color = ::PBench.Portal.GetColorFromModel(portal);
    if (color == null && entityIndex in ::PBench.Portal.ColorByEntityIndex) {
        color = ::PBench.Portal.ColorByEntityIndex[entityIndex];
    }

    local planes = [];
    if ("Plane" in ::PBench && "FindPlanesForPoint" in ::PBench.Plane) {
        planes = ::PBench.Plane.FindPlanesForPoint(origin);
    }

    local state = {
        ent = portal,
        entity_index = entityIndex,
        color = color,
        color_name = ::PBench.Portal.Output.ColorName(color),
        presence = null,
        linked = null,
        detector_touch = null,
        lifecycle = "unknown",
        origin = origin,
        angles = ::PBench.Portal.GetEntityAngles(portal),
        planes = planes
    };
    if ("Segmentation" in ::PBench && "InstanceUid" in ::PBench.Segmentation) {
        state.instance_uid <- ::PBench.Segmentation.InstanceUid(portal);
    }
    return state;
};

::PBench.Portal.PortalInfoExtra <- function(portalInfo) {
    local color = null;
    local colorName = "unknown";
    local entityIndex = -1;
    local origin = null;
    local angles = null;
    local planes = [];
    local ent = null;

    if (portalInfo != null) {
        if ("color" in portalInfo) color = portalInfo.color;
        if ("color_name" in portalInfo) colorName = portalInfo.color_name;
        if ("entity_index" in portalInfo) entityIndex = portalInfo.entity_index;
        if ("origin" in portalInfo) origin = portalInfo.origin;
        if ("angles" in portalInfo) angles = portalInfo.angles;
        if ("planes" in portalInfo) planes = portalInfo.planes;
        if ("ent" in portalInfo) ent = portalInfo.ent;
    }

    local extra = "\"portal_color\":"
        + ::PBench.Portal.Str(colorName);
    if (color == null) {
        extra += ",\"portal_color_index\":null";
    }
    else {
        extra += ",\"portal_color_index\":" + color;
    }
    extra += ",\"portal_entity_index\":" + entityIndex;
    extra += ",\"portal_origin\":" + ::PBench.Portal.VectorJson(origin);
    extra += ",\"portal_angles\":" + ::PBench.Portal.VectorJson(angles);
    extra += ",\"portal_planes\":"
        + ::PBench.Portal.StringArrayJson(planes);
    if (ent != null) {
        extra += ",\"portal_entity\":" + ::PBench.Portal.EntityToJson(ent);
    }
    return extra;
};

::PBench.Portal.DeactivateAll <- function() {
    // Keep the native fizzle evidence on the actual handles. Clearing this
    // table would let the next classname scan resurrect the hidden remnants.
    local previous = ::PBench.Portal.PendingSnapshot != null
        ? ::PBench.Portal.PendingSnapshot.previous : ::PBench.Portal.State.by_color;
    local disappeared = [];
    foreach (color, info in previous) {
        if (info.presence == true) disappeared.append(info);
    }
    ::PBench.Portal.CancelSnapshot();
    local records = {};
    local changed = ::PBench.Portal.State.pair_linked != false;
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "prop_portal")) != null) {
        local info = ::PBench.Portal.BuildPortalState(ent);
        if (info == null || (info.color != 1 && info.color != 2)) continue;
        if (!(info.color in previous) || previous[info.color].ent != ent
            || previous[info.color].lifecycle != "fizzled") changed = true;
        info.lifecycle = "fizzled";
        info.presence = false;
        info.linked = false;
        records.rawset(info.color, info);
    }
    ::PBench.Portal.State.by_color = records;
    ::PBench.Portal.State.pair_linked = false;
    if (changed) ::PBench.Portal.State.revision += 1;
    ::PBench.Portal.State.sampled_time = Time();
    foreach (info in disappeared) {
        ::PBench.Portal.PrintDisappearedEvent(
            info.color_name, info.entity_index, "fizzled", info);
    }
    ::PBench.Portal.RefreshPlaneStatesFromPortal();
    return changed;
};
::PBench.Portal.RefreshPlaneStatesFromPortal <- function() {
    if ("Plane" in ::PBench && "RefreshPlaneStatesFromPortal" in ::PBench.Plane) {
        return ::PBench.Plane.RefreshPlaneStatesFromPortal(::PBench.Portal.State);
    }
    return false;
};

::PBench.Portal.FindStateForEnt <- function(portal) {
    local entityIndex = ::PBench.Portal.GetEntityIndex(portal);
    if (entityIndex >= 0 && "State" in ::PBench.Portal) {
        foreach (color, portalInfo in ::PBench.Portal.State.by_color) {
            if ("entity_index" in portalInfo
                && portalInfo.entity_index == entityIndex) {
                return portalInfo;
            }
        }
    }
    return ::PBench.Portal.BuildPortalState(portal);
};

// Prefer tracked portal handles. Scan only to bootstrap colors that have never
// been observed; a deliberately deactivated color must not be resurrected.
::PBench.Portal.GetObservationEntities <- function() {
    local result = [];
    local known = {};
    foreach (color, info in ::PBench.Portal.State.by_color) {
        if (!("ent" in info)) continue;
        local valid = false;
        try { valid = info.ent != null && info.ent.IsValid(); } catch (e) {}
        if (!valid) continue;
        known.rawset(color, true);
        if (info.presence != false && ::PBench.Portal.IsUsableOrigin(info.ent.GetOrigin())) result.append(info.ent);
    }
    if (known.len() < 2) {
        local ent = null;
        while ((ent = Entities.FindByClassname(ent, "prop_portal")) != null) {
            local color = ::PBench.Portal.GetColorFromModel(ent);
            if (color == null || color in known) continue;
            local info = ::PBench.Portal.BuildPortalState(ent);
            if (info == null) continue;
            ::PBench.Portal.State.by_color.rawset(color, info);
            known.rawset(color, true);
            result.append(ent);
        }
    }
    return result;
};

::PBench.Portal.EntityToJson <- function(ent) {
    if (ent == null) {
        return "null";
    }

    local entityIndex = ::PBench.Portal.GetEntityIndex(ent);
    local isPortal = ::PBench.Portal.GetEntityClassname(ent) == ::PBench.Portal.Classname;
    local portalColor = null;
    if (isPortal) {
        portalColor = ::PBench.Portal.GetColorFromModel(ent);
        if (portalColor == null && entityIndex in ::PBench.Portal.ColorByEntityIndex) {
            portalColor = ::PBench.Portal.ColorByEntityIndex[entityIndex];
        }
    }

    if ("Entity" in ::PBench) {
        local json = ::PBench.Entity.ToCompactJson(ent);
        if (portalColor == null) {
            return json;
        }
        return json.slice(0, json.len() - 1)
            + ",\"portal_color\":"
            + ::PBench.Portal.Str(::PBench.Portal.Output.ColorName(portalColor))
            + ",\"portal_color_index\":"
            + portalColor
            + "}";
    }

    local json = "{";
    json += "\"hit\":true";
    json += ",\"classname\":" + ::PBench.Portal.Str(
        ::PBench.Portal.GetEntityClassname(ent));
    json += ",\"entity_index\":" + entityIndex;
    if (portalColor != null) {
        json += ",\"portal_color\":"
            + ::PBench.Portal.Str(::PBench.Portal.Output.ColorName(portalColor));
        json += ",\"portal_color_index\":" + portalColor;
    }
    json += "}";
    return json;
};

::PBench.Portal.Output.ColorName <- function(color) {
    if (color == 1) {
        return "blue";
    }
    if (color == 2) {
        return "orange";
    }
    return "unknown";
};

::PBench.Portal.Output.OnPlaced <- function(color) {
    // Only playerproxy's successful-placement outputs call this with a color.
    // Legacy ppmod callbacks surviving a module reload pass a table; ignore
    // those discovery/placement callbacks to avoid duplicate events.
    if (typeof color != "integer" || (color != 1 && color != 2)) {
        return false;
    }

    local portal = null;
    local candidate = null;
    while ((candidate = Entities.FindByClassname(candidate, "prop_portal")) != null) {
        local candidateColor = ::PBench.Portal.GetColorFromModel(candidate);
        local index = ::PBench.Portal.GetEntityIndex(candidate);
        if (candidateColor == null && index in ::PBench.Portal.ColorByEntityIndex) {
            candidateColor = ::PBench.Portal.ColorByEntityIndex[index];
        }
        if (candidateColor != color || index < 0
            || !::PBench.Portal.IsUsableOrigin(
                ::PBench.Portal.GetEntityOrigin(candidate))) continue;
        // The benchmark uses the single-player portal pair. Do not attribute
        // an event to an arbitrary handle if a map supplies ambiguous portals.
        if (portal != null) {
            printl("PBench portal warning: ambiguous placed portal color=" + color);
            return false;
        }
        portal = candidate;
    }
    if (portal == null) return false;

    local entityIndex = ::PBench.Portal.GetEntityIndex(portal);
    if (entityIndex < 0) {
        return false;
    }
    ::PBench.Portal.ColorByEntityIndex.rawset(entityIndex, color);

    local portalInfo = ::PBench.Portal.BuildPortalState(portal);
    if (portalInfo == null) {
        return false;
    }
    portalInfo.color = color;
    portalInfo.color_name = ::PBench.Portal.Output.ColorName(color);
    if ("Segmentation" in ::PBench && "InstanceUid" in ::PBench.Segmentation) {
        local instanceUid = ::PBench.Segmentation.InstanceUid(portal);
        if (instanceUid != "") {
            portalInfo.instance_uid <- instanceUid;
        }
    }

    if (color in ::PBench.Portal.State.by_color) {
        local previous = ::PBench.Portal.State.by_color[color];
        if ("entity_index" in previous
            && previous.entity_index != entityIndex
            && previous.entity_index in ::PBench.Portal.ColorByEntityIndex) {
            ::PBench.Portal.ColorByEntityIndex.rawdelete(previous.entity_index);
        }
    }
    ::PBench.Portal.CancelSnapshot();
    portalInfo.lifecycle = "placed";
    portalInfo.presence = true;
    ::PBench.Portal.State.by_color.rawset(color, portalInfo);
    ::PBench.Portal.State.pair_linked = null;
    ::PBench.Portal.State.revision += 1;

    local extra = "\"portal_color\":" + ::PBench.Portal.Str(portalInfo.color_name);
    extra += ",\"device\":\"portal\"";
    extra += ",\"trigger_entity\":"
        + ::PBench.Portal.Str(::PBench.Entity.GetName(portal));
    extra += ",\"trigger_entity_index\":" + entityIndex;
    extra += ",\"trigger_prop_class\":\"prop_portal\"";
    extra += ",\"trigger_function\":\"OnPlacedSuccessfully\"";
    if ("instance_uid" in portalInfo) {
        extra += ",\"instance_uid\":"
            + ::PBench.Portal.Str(portalInfo.instance_uid);
    }
    extra += ",\"private_relations\":{\"placed_on_planes\":[";
    local firstPlane = true;
    foreach (planeId in portalInfo.planes) {
        if (!firstPlane) {
            extra += ",";
        }
        firstPlane = false;
        extra += ::PBench.Portal.Str(planeId);
    }
    extra += "]}";
    ::PBench.PrintEvent("event", extra);
    ::PBench.Portal.RefreshPlaneStatesFromPortal();
    return true;
};

::PBench.Portal.Output.Setup <- function(verbose = true) {
    // Reuse the map's proxy: Source and ppmod expect a single playerproxy.
    // Its outputs exist before the first prop_portal placement, unlike the
    // ppmod.onportal scan which attaches after the first output already fired.
    local proxy = Entities.FindByClassname(null, "logic_playerproxy");
    if (proxy == null) proxy = Entities.CreateByClassname("logic_playerproxy");
    if (proxy == null || !proxy.ValidateScriptScope()) {
        printl("PBench portal warning: playerproxy placement setup failed.");
        return 0;
    }
    local scope = proxy.GetScriptScope();
    if ("PBenchPortalPlacementTracked" in scope) return 0;
    proxy.__KeyValueFromString("OnPrimaryPortalPlaced",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnPlaced(1)\x001B0\x001B-1");
    proxy.__KeyValueFromString("OnSecondaryPortalPlaced",
        "!self\x001BRunScriptCode\x001B::PBench.Portal.Output.OnPlaced(2)\x001B0\x001B-1");
    scope.PBenchPortalPlacementTracked <- true;

    if (verbose) {
        printl("PBench portal placement connected via logic_playerproxy.");
    }
    return 1;
};

// The control-only bootstrap must observe native fizzle outputs as well as the
// full device bootstrap. Named callbacks survive reloads without duplicate I/O.
::PBench.Portal.Output.SetupFizzlers <- function() {
    local count = 0;
    local fizzler = null;
    while ((fizzler = Entities.FindByClassname(fizzler, "trigger_portal_cleanser")) != null) {
        if (!fizzler.ValidateScriptScope()) continue;
        local scope = fizzler.GetScriptScope();
        if ("PBenchPortalFizzleTracked" in scope) continue;
        fizzler.__KeyValueFromString("OnFizzle",
            "worldspawn\x001BRunScriptCode\x001B::PBench.Portal.DeactivateAll()\x001B0\x001B-1");
        scope.PBenchPortalFizzleTracked <- true;
        count += 1;
    }
    return count;
};

IncludeScript("pbench/device/portal_snapshot");
::PBench.Portal.Output.Setup();
::PBench.Portal.Output.SetupFizzlers();

printl("********** PBench Portal **********");
