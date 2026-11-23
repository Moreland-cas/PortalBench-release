printl("********** PBench Gating **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Gating" in ::PBench)) {
    ::PBench.Gating <- {};
}
else {
    ::PBench.Gating = {};
}

// Spec-driven presence gating for agent-facing observations. An entity or
// geometry entry whose active_when predicate is false stays out of
// segmentation snapshots and the seen scan until the predicate holds again;
// device events and progress evaluation are never gated. Expressions are
// sampled once per runtime tick through PredicateExpr (so once/for/handoff
// keep their tick history) and cached here; consumers only read the cache.
// Every failure mode fails open: an unresolvable or never-sampled gate keeps
// the object visible, because hiding a live hazard misleads the agent far
// worse than showing a dead one.
::PBench.Gating.Items <- {};
::PBench.Gating.Active <- {};

::PBench.Gating.Clear <- function() {
    ::PBench.Gating.Items = {};
    ::PBench.Gating.Active = {};
};

// Registration happens while entities are still being declared, so target
// resolvability is only checked later, in Bind (called from FinishSpec).
::PBench.Gating.Register <- function(targetname, activeWhen) {
    if (targetname == null || ("" + targetname) == "") {
        printl("PBench gating warning: register called without targetname.");
        return false;
    }
    if (typeof activeWhen != "bool" && typeof activeWhen != "array") {
        printl("PBench gating warning: invalid active_when for "
            + targetname + "; gate disabled (always visible).");
        return false;
    }
    ::PBench.Gating.Items.rawset("" + targetname, {
        active_when = activeWhen,
        invalid = false
    });
    return true;
};

::PBench.Gating.PredicateResolvable <- function(pred) {
    if (typeof pred != "array" || pred.len() < 2) return false;
    local root = "";
    if ("MapEntity" in ::PBench && "GetPredicateRoot" in ::PBench.MapEntity) {
        root = ::PBench.MapEntity.GetPredicateRoot("" + pred[0]);
    }
    if (root == "" || !(root in ::PBench) || !("Predicate" in ::PBench[root])) {
        return false;
    }
    local method = "" + pred[1];
    // CallPredicate refuses Print* helpers; treat them as unresolvable so a
    // typo can never turn the gate into a permanent hide.
    if (method.len() >= 5 && method.slice(0, 5) == "Print") return false;
    if (!(method in ::PBench[root].Predicate)) return false;
    return typeof ::PBench[root].Predicate[method] == "function";
};

::PBench.Gating.ExprResolvable <- function(expr) {
    if (typeof expr != "array" || expr.len() < 1) return false;
    local head = expr[0];
    if (typeof head == "string"
        && "PredicateExpr" in ::PBench
        && "IsOp" in ::PBench.PredicateExpr
        && ::PBench.PredicateExpr.IsOp(head)) {
        if (head == "handoff") {
            return expr.len() == 4
                && ::PBench.Gating.ExprResolvable(expr[2])
                && ::PBench.Gating.ExprResolvable(expr[3]);
        }
        if (head == "for" || head == "recent") {
            return expr.len() == 3 && ::PBench.Gating.ExprResolvable(expr[2]);
        }
        if (head == "not" || head == "once") {
            return expr.len() == 2 && ::PBench.Gating.ExprResolvable(expr[1]);
        }
        if (expr.len() < 2) return false;
        for (local i = 1; i < expr.len(); i += 1) {
            if (!::PBench.Gating.ExprResolvable(expr[i])) return false;
        }
        return true;
    }
    return ::PBench.Gating.PredicateResolvable(expr);
};

::PBench.Gating.Bind <- function() {
    local bound = 0;
    foreach (targetname, item in ::PBench.Gating.Items) {
        if (typeof item.active_when != "array") continue;
        if (!::PBench.Gating.ExprResolvable(item.active_when)) {
            item.invalid = true;
            printl("PBench gating warning: active_when for " + targetname
                + " references an unresolvable target or predicate;"
                + " gate disabled (always visible).");
            continue;
        }
        bound += 1;
    }
    return bound;
};

::PBench.Gating.Tick <- function() {
    if (::PBench.Gating.Items.len() == 0) return;
    if (!("PredicateExpr" in ::PBench) || !("Sample" in ::PBench.PredicateExpr)) {
        return;
    }
    foreach (targetname, item in ::PBench.Gating.Items) {
        if (item.invalid) continue;
        if (typeof item.active_when == "bool") {
            ::PBench.Gating.Active.rawset(targetname, item.active_when);
            continue;
        }
        try {
            ::PBench.Gating.Active.rawset(
                targetname,
                ::PBench.PredicateExpr.Sample(
                    item.active_when, "gating." + targetname + ".active_when"));
        }
        catch (e) {
            item.invalid = true;
            ::PBench.Gating.Active.rawset(targetname, true);
            printl("PBench gating warning: active_when evaluation failed for "
                + targetname + ": " + e + "; gate disabled (always visible).");
        }
    }
};

// Consumers read the cache; absent, invalid, or never-sampled gates are open.
::PBench.Gating.IsActive <- function(targetname) {
    local key = "" + targetname;
    if (!(key in ::PBench.Gating.Items)) return true;
    local item = ::PBench.Gating.Items[key];
    if (item.invalid) return true;
    if (typeof item.active_when == "bool") return item.active_when;
    if (!(key in ::PBench.Gating.Active)) return true;
    return ::PBench.Gating.Active[key];
};

printl("PBench gating loaded.");
printl("********** PBench Gating **********");
