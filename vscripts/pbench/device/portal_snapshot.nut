// Concurrent detector sampling. State.by_color is the only retained portal
// snapshot, including native lifecycle evidence. PendingSnapshot contains
// temporary I/O and the previous sample. No Python truth is written back.
if ("CancelSnapshot" in ::PBench.Portal) ::PBench.Portal.CancelSnapshot();
::PBench.Portal.PendingSnapshot <- null;
::PBench.Portal.SnapshotMarker <- "__PBENCH_PORTAL_SNAPSHOT__";

::PBench.Portal.CancelSnapshot <- function(token = null) {
    local pending = ::PBench.Portal.PendingSnapshot;
    if (pending == null || (token != null && pending.token != token)) return;
    ::PBench.Portal.PendingSnapshot = null;
    // Invalidate only the in-flight sample, never a newer completed request.
    ::PBench.Portal.State.pair_linked = null;
    ::PBench.Portal.State.sampled_time = null;
    foreach (color, info in ::PBench.Portal.State.by_color) {
        info.presence = info.lifecycle == "fizzled" ? false : null;
        info.linked = info.lifecycle == "fizzled" ? false : null;
        info.detector_touch = null;
    }
    foreach (color, detector in pending.detectors) {
        try { if (detector != null && detector.IsValid()) detector.Destroy(); }
        catch (e) {}
    }
    ::PBench.Portal.RefreshPlaneStatesFromPortal();
    printl(::PBench.Portal.SnapshotMarker + pending.token
        + ":{\"token\":" + ::PBench.Json.String(pending.token)
        + ",\"cancelled\":true}");
};

::PBench.Portal.SnapshotJson <- function(token) {
    local state = ::PBench.Portal.State;
    local json = "{\"token\":" + ::PBench.Json.String(token)
        + ",\"revision\":" + state.revision
        + ",\"sampled_time\":" + (state.sampled_time == null ? "null" : state.sampled_time)
        + ",\"pair_linked\":" + (state.pair_linked == null ? "null"
            : ::PBench.Portal.BoolJson(state.pair_linked))
        + ",\"portals\":[";
    local first = true;
    foreach (color, info in state.by_color) {
        if (!first) json += ",";
        first = false;
        json += "{\"portal_color\":" + ::PBench.Json.String(info.color_name)
            + ",\"entity_index\":" + info.entity_index
            + ",\"origin\":" + ::PBench.Portal.VectorJson(info.origin)
            + ",\"presence\":" + (info.presence == null ? "null"
                : ::PBench.Portal.BoolJson(info.presence))
            + ",\"lifecycle\":" + ::PBench.Json.String(info.lifecycle)
            + ",\"detector_touch\":" + (info.detector_touch == null ? "null"
                : ::PBench.Portal.BoolJson(info.detector_touch))
            + ",\"linked\":" + (info.linked == null ? "null"
                : ::PBench.Portal.BoolJson(info.linked)) + "}";
    }
    return json + "]}";
};

::PBench.Portal.SnapshotTouch <- function(token, color, linked) {
    local pending = ::PBench.Portal.PendingSnapshot;
    if (pending == null || pending.token != token || !(color in pending.detectors)) return;
    local result = pending.results[color];
    result.presence = true;
    if (linked) result.linked = true;
};

// Retain proof from placement or a linked sample on the same unmoved handle.
// Losing the other portal does not erase that proof. Negative or unavailable
// contact in a completed sample invalidates it; cancellation retains lifecycle
// evidence while clearing current results. Native fizzle evidence always wins.
::PBench.Portal.ResolveSnapshotLifecycle <- function(lifecycle, touch, linked) {
    if (lifecycle == "fizzled") return "fizzled";
    if (touch != true) return "unknown";
    if (lifecycle == "placed" || lifecycle == "observed") return lifecycle;
    return linked == true ? "observed" : "unknown";
};

// Raw touch remains true for fizzler-cleared remnants. Cold unlinked contact
// is ambiguous without placement or an earlier confirmed linked sample.
::PBench.Portal.ResolveSnapshotPresence <- function(lifecycle, touch, linked) {
    if (lifecycle == "fizzled" || touch == false) return false;
    if (linked == true || ((lifecycle == "placed" || lifecycle == "observed")
        && touch == true)) return true;
    return null;
};

::PBench.Portal.FinishSnapshot <- function(token) {
    local pending = ::PBench.Portal.PendingSnapshot;
    if (pending == null || pending.token != token || pending.remaining != 0) return;
    local state = ::PBench.Portal.State;
    foreach (color, info in state.by_color) {
        local result = pending.results[color];
        local origin = ::PBench.Portal.GetEntityOrigin(info.ent);
        local angles = ::PBench.Portal.GetEntityAngles(info.ent);
        // Do not attribute a probe at an old transform to a moved portal.
        local same = origin != null && angles != null
            && (origin - info.origin).Length() < 0.001
            && (angles - info.angles).Length() < 0.001;
        if (same && result.available) {
            info.detector_touch = result.presence;
            info.linked = result.linked;
        }
        info.lifecycle = ::PBench.Portal.ResolveSnapshotLifecycle(
            info.lifecycle, info.detector_touch, info.linked);
        info.presence = ::PBench.Portal.ResolveSnapshotPresence(
            info.lifecycle, info.detector_touch, info.linked);
        if (info.lifecycle == "fizzled") info.linked = false;
    }
    // A missing or confirmed absent color proves that this pair is not linked.
    // Otherwise require both sampled entries; unknown never inherits history.
    local pair = false;
    if (1 in state.by_color && 2 in state.by_color) {
        local blue = state.by_color[1];
        local orange = state.by_color[2];
        if (blue.presence == false || orange.presence == false
            || blue.linked == false || orange.linked == false) pair = false;
        else if (blue.linked == true && orange.linked == true) pair = true;
        else pair = null;
    }
    state.pair_linked = pair;
    state.sampled_time = Time();
    state.revision += 1;
    ::PBench.Portal.PendingSnapshot = null;
    ::PBench.Portal.RefreshPlaneStatesFromPortal();
    foreach (color, previous in pending.previous) {
        if (previous.presence != true) continue;
        local missing = !(color in state.by_color);
        local gone = missing || state.by_color[color].presence == false;
        if (gone) ::PBench.Portal.PrintDisappearedEvent(
            color == 1 ? "blue" : "orange", previous.entity_index,
            missing ? "removed" : "invalidated", previous);
    }
    printl(::PBench.Portal.SnapshotMarker + token + ":"
        + ::PBench.Portal.SnapshotJson(token));
};

::PBench.Portal.FinishSnapshotProbe <- function(token, color) {
    local pending = ::PBench.Portal.PendingSnapshot;
    if (pending == null || pending.token != token || !(color in pending.detectors)) return;
    local detector = pending.detectors[color];
    pending.detectors.rawdelete(color);
    try { if (detector != null && detector.IsValid()) detector.Destroy(); } catch (e) {}
    pending.remaining -= 1;
    ::PBench.Portal.FinishSnapshot(token);
};

::PBench.Portal.RequestSnapshot <- function(token) {
    if (typeof token != "string" || token.len() == 0) throw "invalid snapshot token";
    foreach (c in token) {
        if (!((c >= 48 && c <= 57) || (c >= 65 && c <= 90)
            || (c >= 97 && c <= 122) || c == 95)) throw "invalid snapshot token";
    }
    ::PBench.Portal.CancelSnapshot();
    ::PBench.Portal.Output.SetupFizzlers();
    local previous = ::PBench.Portal.State.by_color;
    local records = {};
    local ambiguous = {};
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "prop_portal")) != null) {
        local info = ::PBench.Portal.BuildPortalState(ent);
        if (info == null || (info.color != 1 && info.color != 2)) continue;
        if (info.color in previous && previous[info.color].ent == ent) {
            local old = previous[info.color];
            if (old.lifecycle == "fizzled") info.lifecycle = "fizzled";
            else if ((old.lifecycle == "placed" || old.lifecycle == "observed")
                && info.angles != null && old.angles != null
                && (info.origin - old.origin).Length() < 0.001
                && (info.angles - old.angles).Length() < 0.001) info.lifecycle = old.lifecycle;
        }
        if (info.color in records) ambiguous.rawset(info.color, true);
        records.rawset(info.color, info);
    }
    ::PBench.Portal.State.by_color = records;
    ::PBench.Portal.State.pair_linked = null;
    ::PBench.Portal.State.sampled_time = null;
    local pending = { token = token, previous = previous, results = {},
        detectors = {}, remaining = records.len() };
    ::PBench.Portal.PendingSnapshot = pending;
    // Unknown planes must not retain confirmed portal_on from the old sample.
    ::PBench.Portal.RefreshPlaneStatesFromPortal();
    foreach (color, info in records) {
        local result = { presence = false, linked = false, available = false };
        pending.results.rawset(color, result);
        local detector = null;
        if (!(color in ambiguous)) detector = Entities.CreateByClassname("func_portal_detector");
        if (detector == null) {
            pending.remaining -= 1;
            continue;
        }
        result.available = true;
        pending.detectors.rawset(color, detector);
        detector.__KeyValueFromInt("Solid", 3);
        detector.__KeyValueFromInt("CollisionGroup", 10);
        detector.__KeyValueFromInt("CheckAllIDs", 1);
        detector.SetAbsOrigin(info.origin);
        detector.SetSize(Vector(-0.1, -0.1, -0.1), Vector(0.1, 0.1, 0.1));
        // Register outputs before Enable. This retains the existing ppmod
        // detector/FireUser1 ordering, whose live boundary must be validated.
        local call = "::PBench.Portal.SnapshotTouch(\"" + token + "\"," + color;
        detector.__KeyValueFromString(color == 1 ? "OnStartTouchPortal1" : "OnStartTouchPortal2",
            "!self\x001BRunScriptCode\x001B" + call + ",false)\x001B0\x001B1");
        detector.__KeyValueFromString("OnStartTouchLinkedPortal",
            "!self\x001BRunScriptCode\x001B" + call + ",true)\x001B0\x001B1");
        detector.__KeyValueFromString("OnUser1",
            "!self\x001BRunScriptCode\x001B::PBench.Portal.FinishSnapshotProbe(\""
                + token + "\"," + color + ");if(self.IsValid())self.Destroy()\x001B0\x001B1");
        EntFireByHandle(detector, "Enable", "", 0.0, null, null);
        EntFireByHandle(detector, "FireUser1", "", 0.0, null, null);
    }
    ::PBench.Portal.FinishSnapshot(token);
};
