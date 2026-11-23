printl("********** PBench Progress **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Progress" in ::PBench)) {
    ::PBench.Progress <- {};
}
else {
    ::PBench.Progress = {};
}

::PBench.Progress.Debug <- false;
::PBench.Progress.Specs <- {};
::PBench.Progress.Order <- [];
::PBench.Progress.Done <- {};

::PBench.Progress.Str <- function(value) {
    if (value == null) {
        return "";
    }
    return "" + value;
};

::PBench.Progress.IsOp <- function(name) {
    return name == "and"
        || name == "or"
        || name == "not"
        || name == "after"
        || name == "for";
};

::PBench.Progress.GetPredicateRootForTarget <- function(targetname) {
    if ("MapEntity" in ::PBench
        && "GetPredicateRoot" in ::PBench.MapEntity) {
        return ::PBench.MapEntity.GetPredicateRoot(targetname);
    }
    return "";
};

::PBench.Progress.EvalPredicate <- function(pred) {
    if ("PredicateExpr" in ::PBench && "EvalPredicate" in ::PBench.PredicateExpr) {
        return ::PBench.PredicateExpr.EvalPredicate(pred);
    }
    return false;
};

::PBench.Progress.EvalExpression <- function(expr) {
    if ("PredicateExpr" in ::PBench && "Eval" in ::PBench.PredicateExpr) {
        return ::PBench.PredicateExpr.Eval(expr, "progress.expression");
    }
    return false;
};

::PBench.Progress.EvalSpec <- function(spec) {
    if (!("predicates" in spec) || spec.predicates == null) {
        return false;
    }
    if ("PredicateExpr" in ::PBench && "Eval" in ::PBench.PredicateExpr) {
        local id = "";
        if ("id" in spec) {
            id = ::PBench.Progress.Str(spec.id);
        }
        else if ("index" in spec) {
            id = ::PBench.Progress.Str(spec.index);
        }
        if (id == "") {
            id = "progress";
        }
        return ::PBench.PredicateExpr.Eval(spec.predicates, id + ".predicates");
    }
    return false;
};

::PBench.Progress.Now <- function() {
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.Progress.PrintEvent <- function(progressId, skippedIds = null) {
    local progressValue = ::PBench.Progress.Str(progressId);
    if (progressId in ::PBench.Progress.Specs
        && "index" in ::PBench.Progress.Specs[progressId]) {
        progressValue = "" + ::PBench.Progress.Specs[progressId].index;
    }

    local extra = "\"progress_id\":" + ::PBench.Json.String(progressValue);
    if (skippedIds != null && skippedIds.len() > 0) {
        extra += ",\"skipped_progress_ids\":[";
        foreach (index, skippedId in skippedIds) {
            if (index > 0) extra += ",";
            extra += ::PBench.Json.String(skippedId);
        }
        extra += "]";
    }
    if ("Effort" in ::PBench && "EventExtraJson" in ::PBench.Effort) {
        local effortExtra = ::PBench.Effort.EventExtraJson();
        if (effortExtra != "") {
            extra += "," + effortExtra;
        }
    }

    ::PBench.PrintEvent("progress", extra, ::PBench.Progress.Now());
};

::PBench.Progress.Reset <- function(clearSpecs = true) {
    if (clearSpecs) {
        ::PBench.Progress.Specs = {};
        ::PBench.Progress.Order = [];
    }
    ::PBench.Progress.Done = {};
    if ("PredicateExpr" in ::PBench && "Reset" in ::PBench.PredicateExpr) {
        ::PBench.PredicateExpr.Reset();
    }
};

::PBench.Progress.RegisterSpec <- function(progressSpec) {
    local id = "";
    if ("id" in progressSpec) {
        id = ::PBench.Progress.Str(progressSpec.id);
    }
    else if ("index" in progressSpec) {
        id = ::PBench.Progress.Str(progressSpec.index);
    }

    if (id == "") {
        printl("PBench progress warning: progress spec missing id/index.");
        return false;
    }

    progressSpec.rawset("id", id);
    if (!(id in ::PBench.Progress.Specs)) {
        ::PBench.Progress.Order.append(id);
    }
    ::PBench.Progress.Specs.rawset(id, progressSpec);
    return true;
};

::PBench.Progress.IsDone <- function(id) {
    return id in ::PBench.Progress.Done && ::PBench.Progress.Done[id];
};

// Pseudo-device predicates so spec expressions can reference milestone state,
// e.g. active_when: "(progress, IsDone, solved)". Device.CallPredicate passes
// the literal targetname as the first argument, mirroring real device
// predicates; IsDone includes milestones credited by a later checkpoint.
::PBench.Progress.Predicate <- {
    IsDone = function(targetname, progressId) {
        return ::PBench.Progress.IsDone(::PBench.Progress.Str(progressId));
    }
};

::PBench.Progress.Mark <- function(id, includeTargetAsSkipped = false) {
    if (::PBench.Progress.IsDone(id)) {
        return false;
    }
    local position = null;
    foreach (index, registeredId in ::PBench.Progress.Order) {
        if (registeredId == id) {
            position = index;
            break;
        }
    }
    if (position == null) return false;
    local skippedIds = [];
    for (local i = 0; i < position; i += 1) {
        local earlierId = ::PBench.Progress.Order[i];
        if (::PBench.Progress.IsDone(earlierId)) continue;
        local earlierSpec = ::PBench.Progress.Specs[earlierId];
        skippedIds.append("" + ("index" in earlierSpec ? earlierSpec.index : earlierId));
    }
    if (includeTargetAsSkipped) {
        local targetSpec = ::PBench.Progress.Specs[id];
        skippedIds.append("" + ("index" in targetSpec ? targetSpec.index : id));
    }
    // Emit credited milestones in order at the current pose/time. Existing
    // events retain their original timestamps and effort snapshots.
    for (local i = 0; i <= position; i += 1) {
        local completedId = ::PBench.Progress.Order[i];
        if (::PBench.Progress.IsDone(completedId)) continue;
        ::PBench.Progress.Done.rawset(completedId, true);
        ::PBench.Progress.PrintEvent(completedId, completedId == id ? skippedIds : null);
    }
    // All prefix events and latches must exist before terminal settlement.
    if ("Completion" in ::PBench) ::PBench.Completion.OnProgress(id);
    return true;
};

::PBench.Progress.Tick <- function() {
    if ("Completion" in ::PBench && ::PBench.Completion.LifeTime != null
        && !::PBench.Completion.Settling) return;
    local usePredicateExpr = false;
    if ("PredicateExpr" in ::PBench
        && "BeginTick" in ::PBench.PredicateExpr
        && "SampleSpec" in ::PBench.PredicateExpr
        && "EndTick" in ::PBench.PredicateExpr) {
        usePredicateExpr = true;
    }
    if (usePredicateExpr) {
        ::PBench.PredicateExpr.BeginTick();
    }

    foreach (id in ::PBench.Progress.Order) {
        if (!(id in ::PBench.Progress.Specs)) {
            continue;
        }
        local spec = ::PBench.Progress.Specs[id];
        // Sample every expression once, including temporal children, after
        // earlier milestones have been marked so explicit IsDone dependencies
        // can succeed in this tick. Never stop at an unmet checkpoint.
        if (usePredicateExpr) ::PBench.PredicateExpr.SampleSpec(spec);
        if (::PBench.Progress.IsDone(id)) {
            continue;
        }
        if (::PBench.Progress.EvalSpec(spec)) {
            ::PBench.Progress.Mark(id);
            continue;
        }
    }

    if (usePredicateExpr) {
        ::PBench.PredicateExpr.EndTick();
    }
};

printl("PBench progress loaded.");
printl("********** PBench Progress **********");
