// Atomic, game-thread terminal snapshot. No additional simulation grace period.
::PBench.Completion <- {
    Enabled = false, Exit = null, LifeTime = null, Snapshot = null, Settling = false
};

::PBench.Completion.Reset <- function(clearSpec = false) {
    if (clearSpec) ::PBench.Completion.Exit = null;
    ::PBench.Completion.LifeTime = null;
    ::PBench.Completion.Snapshot = null;
    ::PBench.Completion.Settling = false;
};

::PBench.Completion.RegisterEntity <- function(spec) {
    if ("name" in spec && spec.name == "exit_door"
        && spec.classname == "prop_testchamber_door") {
        ::PBench.Completion.Exit = spec;
    }
};

::PBench.Completion.Finish <- function(reason, sampleProgress = false) {
    if (!::PBench.Completion.Enabled || ::PBench.Completion.LifeTime != null) return false;
    ::PBench.Completion.LifeTime = ::PBench.Runtime.Now();
    ::PBench.Completion.Settling = true;
    local error = null;
    try {
        // Capture effort at the terminal pose before normal predicate evaluation.
        ::PBench.Effort.Tick();
        if (sampleProgress) ::PBench.Progress.Tick();
        // Crossing the configured exit is itself the final checkpoint, even
        // if its authored predicate did not fire. Mark emits the missing prefix.
        if (reason == "exit_door" && ::PBench.Progress.Order.len() > 0) {
            local order = ::PBench.Progress.Order;
            ::PBench.Progress.Mark(order[order.len() - 1], true);
        }
    }
    catch (e) { error = "" + e; }
    local ids = [];
    foreach (id in ::PBench.Progress.Order) {
        if (!::PBench.Progress.IsDone(id)) continue;
        local spec = ::PBench.Progress.Specs[id];
        ids.append(::PBench.Json.String("" + ("index" in spec ? spec.index : id)));
    }
    local json = "{\"event_type\":\"task_terminal\",\"protocol\":1";
    json += ",\"map_id\":" + ::PBench.Json.String(::PBench.Runtime.MapId);
    json += ",\"life_time\":" + ::PBench.Completion.LifeTime;
    json += ",\"reason\":" + ::PBench.Json.String(reason);
    json += ",\"progress_total\":" + ::PBench.Progress.Order.len();
    json += ",\"progress_ids\":[";
    foreach (index, id in ids) { if (index > 0) json += ","; json += id; }
    json += "],\"settlement_error\":" + ::PBench.Json.NullableString(error);
    json += ",\"effort\":" + ::PBench.Effort.SnapshotJson() + "}";
    ::PBench.Completion.Snapshot = json;
    ::PBench.Completion.Settling = false;
    ::PBench.PrintEventJson(json);
    return true;
};

::PBench.Completion.OnDoorPass <- function(door) {
    local spec = ::PBench.Completion.Exit;
    if (spec == null || door == null || door.GetName() != spec.targetname) return false;
    if ("entity_index" in spec && spec.entity_index != null
        && door.entindex() != spec.entity_index) return false;
    return ::PBench.Completion.Finish("exit_door", true);
};

::PBench.Completion.OnProgress <- function(id) {
    local order = ::PBench.Progress.Order;
    if (order.len() > 0 && id == order[order.len() - 1]) {
        ::PBench.Completion.Finish("progress");
    }
};

::PBench.Completion.SnapshotJson <- function() {
    return ::PBench.Completion.Snapshot == null ? "null" : ::PBench.Completion.Snapshot;
};
