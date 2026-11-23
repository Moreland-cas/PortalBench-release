printl("********** PBench PredicateExpr **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("PredicateExpr" in ::PBench)) {
    ::PBench.PredicateExpr <- {};
}
else {
    ::PBench.PredicateExpr = {};
}

::PBench.PredicateExpr.Debug <- false;
::PBench.PredicateExpr.Curr <- {};
::PBench.PredicateExpr.HoldSince <- {};
::PBench.PredicateExpr.HandoffStates <- {};
::PBench.PredicateExpr.OnceStates <- {};
::PBench.PredicateExpr.RecentEdges <- {};
::PBench.PredicateExpr.RecentPrev <- {};

::PBench.PredicateExpr.Str <- function(value) {
    if (value == null) {
        return "";
    }
    return "" + value;
};

::PBench.PredicateExpr.Now <- function() {
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.PredicateExpr.ToFloat <- function(value, fallback = 0.0) {
    if (typeof value == "float" || typeof value == "integer") {
        return value.tofloat();
    }
    try {
        return ("" + value).tofloat();
    }
    catch (e) {
        return fallback;
    }
};

::PBench.PredicateExpr.IsOp <- function(name) {
    return name == "and"
        || name == "or"
        || name == "not"
        || name == "once"
        || name == "handoff"
        || name == "for"
        || name == "recent";
};

::PBench.PredicateExpr.GetPredicateRootForTarget <- function(targetname) {
    if ("MapEntity" in ::PBench
        && "GetPredicateRoot" in ::PBench.MapEntity) {
        return ::PBench.MapEntity.GetPredicateRoot(targetname);
    }
    return "";
};

::PBench.PredicateExpr.EvalPredicate <- function(pred) {
    if (typeof pred != "array" || pred.len() < 2) {
        return false;
    }

    local targetname = ::PBench.PredicateExpr.Str(pred[0]);
    local methodName = ::PBench.PredicateExpr.Str(pred[1]);
    local root = ::PBench.PredicateExpr.GetPredicateRootForTarget(targetname);
    if (root == "" || ::PBench.PredicateExpr.IsOp(methodName)) {
        return false;
    }

    local args = [];
    args.append(targetname);
    for (local i = 2; i < pred.len(); i += 1) {
        args.append(::PBench.PredicateExpr.Str(pred[i]));
    }
    if ("Device" in ::PBench && "CallPredicate" in ::PBench.Device) {
        return ::PBench.Device.CallPredicate(root, methodName, args);
    }
    return false;
};

::PBench.PredicateExpr.Reset <- function() {
    ::PBench.PredicateExpr.Curr = {};
    ::PBench.PredicateExpr.HoldSince = {};
    ::PBench.PredicateExpr.HandoffStates = {};
    ::PBench.PredicateExpr.OnceStates = {};
    ::PBench.PredicateExpr.RecentEdges = {};
    ::PBench.PredicateExpr.RecentPrev = {};
};

::PBench.PredicateExpr.BeginTick <- function() {
    ::PBench.PredicateExpr.Curr = {};
};

::PBench.PredicateExpr.EndTick <- function() {
    ::PBench.PredicateExpr.Curr = {};
};

::PBench.PredicateExpr.Cache <- function(key, value) {
    ::PBench.PredicateExpr.Curr.rawset(key, value);
    return value;
};

::PBench.PredicateExpr.HandoffDebug <- function(key, message) {
    if (::PBench.PredicateExpr.Debug) {
        printl("PBench handoff debug: key=" + key + " " + message);
    }
};

::PBench.PredicateExpr.HandoffStage <- function(expr) {
    if (typeof expr == "array"
        && expr.len() == 3
        && ::PBench.PredicateExpr.Str(expr[0]) == "for") {
        return {
            condition = expr[2],
            duration = ::PBench.PredicateExpr.ToFloat(expr[1], 0.0)
        };
    }
    return {
        condition = expr,
        duration = 0.0
    };
};

::PBench.PredicateExpr.NewHandoffState <- function() {
    return {
        phase = "wait_first",
        first_started_at = null,
        first_ended_at = null,
        second_started_at = null,
        second_armed = false,
        previous_first = false,
        previous_second = false,
        done = false
    };
};

::PBench.PredicateExpr.RestartHandoff <- function(
    state,
    now,
    first,
    firstDuration) {
    state.phase = "wait_first";
    state.first_started_at = first ? now : null;
    state.first_ended_at = null;
    state.second_started_at = null;
    state.second_armed = false;
    state.done = false;
    if (first && firstDuration <= 0.0) {
        state.phase = "first_qualified";
    }
};

::PBench.PredicateExpr.StartHandoffSecond <- function(
    state,
    now,
    secondDuration,
    key) {
    state.second_started_at = now;
    ::PBench.PredicateExpr.HandoffDebug(key, "second_started time=" + now);
    if (secondDuration <= 0.0) {
        state.phase = "done";
        state.done = true;
        ::PBench.PredicateExpr.HandoffDebug(key, "done duration=0");
    }
    else {
        state.phase = "track_second";
    }
};

::PBench.PredicateExpr.SampleHandoff <- function(expr, key) {
    if (expr.len() != 4) {
        return false;
    }

    local maxGap = ::PBench.PredicateExpr.ToFloat(expr[1], -1.0);
    if (maxGap < 0.0) {
        return false;
    }
    local firstStage = ::PBench.PredicateExpr.HandoffStage(expr[2]);
    local secondStage = ::PBench.PredicateExpr.HandoffStage(expr[3]);
    if (firstStage.duration < 0.0 || secondStage.duration < 0.0) {
        return false;
    }

    if (!(key in ::PBench.PredicateExpr.HandoffStates)) {
        ::PBench.PredicateExpr.HandoffStates.rawset(
            key,
            ::PBench.PredicateExpr.NewHandoffState());
    }
    local state = ::PBench.PredicateExpr.HandoffStates[key];
    if (state.done) {
        return true;
    }

    // Handoff stages are deliberately limited to boolean expressions with
    // at most one outer `for`, so both base conditions can be sampled every
    // tick to detect strict non-overlapping edges.
    local first = ::PBench.PredicateExpr.Sample(
        firstStage.condition,
        key + ".first_condition");
    local second = ::PBench.PredicateExpr.Sample(
        secondStage.condition,
        key + ".second_condition");
    local now = ::PBench.PredicateExpr.Now();

    if (state.phase == "wait_first") {
        if (first) {
            if (state.first_started_at == null) {
                state.first_started_at = now;
            }
            if (now - state.first_started_at >= firstStage.duration) {
                state.phase = "first_qualified";
                ::PBench.PredicateExpr.HandoffDebug(
                    key,
                    "first_qualified time=" + now);
            }
        }
        else {
            state.first_started_at = null;
        }
    }
    else if (state.phase == "first_qualified") {
        if (!first) {
            state.first_ended_at = now;
            ::PBench.PredicateExpr.HandoffDebug(
                key,
                "first_ended time=" + now);
            if (second && !state.previous_second) {
                ::PBench.PredicateExpr.StartHandoffSecond(
                    state,
                    now,
                    secondStage.duration,
                    key);
            }
            else {
                state.phase = "wait_second";
                state.second_armed = !second;
            }
        }
    }
    else if (state.phase == "wait_second") {
        if (first) {
            ::PBench.PredicateExpr.HandoffDebug(
                key,
                "reset reason=first_restarted_before_second");
            ::PBench.PredicateExpr.RestartHandoff(
                state,
                now,
                first,
                firstStage.duration);
        }
        else if (state.first_ended_at == null
            || now - state.first_ended_at > maxGap) {
            ::PBench.PredicateExpr.HandoffDebug(
                key,
                "reset reason=gap_timeout time=" + now);
            ::PBench.PredicateExpr.RestartHandoff(
                state,
                now,
                first,
                firstStage.duration);
        }
        else if (!second) {
            state.second_armed = true;
        }
        else if (state.second_armed && !state.previous_second) {
            ::PBench.PredicateExpr.StartHandoffSecond(
                state,
                now,
                secondStage.duration,
                key);
        }
    }
    else if (state.phase == "track_second") {
        if (first || !second) {
            ::PBench.PredicateExpr.HandoffDebug(
                key,
                "reset reason=second_interrupted");
            ::PBench.PredicateExpr.RestartHandoff(
                state,
                now,
                first,
                firstStage.duration);
        }
        else if (state.second_started_at != null
            && now - state.second_started_at >= secondStage.duration) {
            state.phase = "done";
            state.done = true;
            ::PBench.PredicateExpr.HandoffDebug(
                key,
                "done time=" + now);
        }
    }

    state.previous_first = first;
    state.previous_second = second;
    return state.done;
};

::PBench.PredicateExpr.Sample <- function(expr, key) {
    if (key in ::PBench.PredicateExpr.Curr) {
        return ::PBench.PredicateExpr.Curr[key];
    }

    if (typeof expr != "array" || expr.len() < 1) {
        return ::PBench.PredicateExpr.Cache(key, false);
    }

    local name = ::PBench.PredicateExpr.Str(expr[0]);
    if (!::PBench.PredicateExpr.IsOp(name)) {
        return ::PBench.PredicateExpr.Cache(
            key,
            ::PBench.PredicateExpr.EvalPredicate(expr));
    }

    if (name == "not") {
        if (expr.len() != 2) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        return ::PBench.PredicateExpr.Cache(
            key,
            !::PBench.PredicateExpr.Sample(expr[1], key + ".1"));
    }

    if (name == "once") {
        if (expr.len() != 2) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local wasTrue = key in ::PBench.PredicateExpr.OnceStates
            && ::PBench.PredicateExpr.OnceStates[key];
        local child = ::PBench.PredicateExpr.Sample(expr[1], key + ".1");
        if (child && !wasTrue) {
            ::PBench.PredicateExpr.OnceStates.rawset(key, true);
        }
        return ::PBench.PredicateExpr.Cache(key, wasTrue);
    }

    if (name == "and") {
        if (expr.len() < 2) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local result = true;
        for (local i = 1; i < expr.len(); i += 1) {
            if (!::PBench.PredicateExpr.Sample(expr[i], key + "." + i)) {
                result = false;
            }
        }
        return ::PBench.PredicateExpr.Cache(key, result);
    }

    if (name == "or") {
        if (expr.len() < 2) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local result = false;
        for (local i = 1; i < expr.len(); i += 1) {
            if (::PBench.PredicateExpr.Sample(expr[i], key + "." + i)) {
                result = true;
            }
        }
        return ::PBench.PredicateExpr.Cache(key, result);
    }

    if (name == "handoff") {
        return ::PBench.PredicateExpr.Cache(
            key,
            ::PBench.PredicateExpr.SampleHandoff(expr, key));
    }

    if (name == "for") {
        if (expr.len() != 3) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local seconds = ::PBench.PredicateExpr.ToFloat(expr[1], 0.0);
        local child = ::PBench.PredicateExpr.Sample(expr[2], key + ".1");
        if (!child) {
            if (key in ::PBench.PredicateExpr.HoldSince) {
                ::PBench.PredicateExpr.HoldSince.rawdelete(key);
            }
            return ::PBench.PredicateExpr.Cache(key, false);
        }

        local now = ::PBench.PredicateExpr.Now();
        if (!(key in ::PBench.PredicateExpr.HoldSince)) {
            ::PBench.PredicateExpr.HoldSince.rawset(key, now);
        }
        local since = ::PBench.PredicateExpr.HoldSince[key];
        return ::PBench.PredicateExpr.Cache(key, now - since >= seconds);
    }

    // recent: true while the child's latest false->true transition (the
    // current tick counts as an edge, matching a hazard that vanishes the
    // moment its button is pressed) is no more than x seconds old. Unlike a
    // level window this stays correct for latched buttons whose IsPressed
    // never returns to false.
    if (name == "recent") {
        if (expr.len() != 3) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local seconds = ::PBench.PredicateExpr.ToFloat(expr[1], 0.0);
        local prev = key in ::PBench.PredicateExpr.RecentPrev
            && ::PBench.PredicateExpr.RecentPrev[key];
        local child = ::PBench.PredicateExpr.Sample(expr[2], key + ".1");
        if (child && !prev) {
            ::PBench.PredicateExpr.RecentEdges.rawset(
                key, ::PBench.PredicateExpr.Now());
        }
        ::PBench.PredicateExpr.RecentPrev.rawset(key, child);
        if (!(key in ::PBench.PredicateExpr.RecentEdges)) {
            return ::PBench.PredicateExpr.Cache(key, false);
        }
        local age = ::PBench.PredicateExpr.Now()
            - ::PBench.PredicateExpr.RecentEdges[key];
        return ::PBench.PredicateExpr.Cache(key, age <= seconds);
    }

    return ::PBench.PredicateExpr.Cache(key, false);
};

::PBench.PredicateExpr.Eval <- function(expr, key) {
    if (!(key in ::PBench.PredicateExpr.Curr)) {
        ::PBench.PredicateExpr.Sample(expr, key);
    }
    if (key in ::PBench.PredicateExpr.Curr) {
        return ::PBench.PredicateExpr.Curr[key];
    }
    return false;
};

::PBench.PredicateExpr.SampleSpec <- function(spec) {
    if (!("predicates" in spec) || spec.predicates == null) {
        return false;
    }
    local id = "";
    if ("id" in spec) {
        id = ::PBench.PredicateExpr.Str(spec.id);
    }
    else if ("index" in spec) {
        id = ::PBench.PredicateExpr.Str(spec.index);
    }
    if (id == "") {
        return false;
    }
    return ::PBench.PredicateExpr.Sample(spec.predicates, id + ".predicates");
};

::PBench.PredicateExpr.SampleAll <- function(specs, order) {
    if (typeof order == "array") {
        foreach (id in order) {
            if (id in specs) {
                ::PBench.PredicateExpr.SampleSpec(specs[id]);
            }
        }
        return true;
    }

    foreach (id, spec in specs) {
        ::PBench.PredicateExpr.SampleSpec(spec);
    }
    return true;
};

printl("PBench predicate expr loaded.");
printl("********** PBench PredicateExpr **********");
