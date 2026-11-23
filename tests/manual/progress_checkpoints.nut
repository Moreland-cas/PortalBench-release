// Standalone VM regression: load predicate_expr.nut and progress.nut first.
// No game entities, map reloads, or live PBench runtime are needed.
::PBench.Test <- { now = 0.0, events = [], states = {}, terminalCalls = 0 };
::PBench.Runtime <- { Now = function() { return ::PBench.Test.now; } };
::PBench.Json <- { String = function(value) { return "\"" + value + "\""; } };
::PBench.Effort <- {
    EventExtraJson = function() { return "\"effort\":{\"path_integral\":42}"; }
};
::PBench.PrintEvent <- function(kind, extra, time) {
    ::PBench.Test.events.append({kind = kind, extra = extra, time = time});
};
::PBench.MapEntity <- {
    GetPredicateRoot = function(target) { return target == "progress" ? "Progress" : "Test"; }
};
::PBench.Device <- {
    CallPredicate = function(root, method, args) {
        if (root == "Progress") return ::PBench.Progress.Predicate.IsDone(args[0], args[1]);
        return args[0] in ::PBench.Test.states && ::PBench.Test.states[args[0]];
    }
};
::PBench.Completion <- {
    LifeTime = null, Settling = false,
    OnProgress = function(id) {
        local order = ::PBench.Progress.Order;
        if (id != order[order.len() - 1]) return;
        // Terminal settlement must see the complete prefix and its events.
        foreach (key in order) assert(::PBench.Progress.IsDone(key));
        assert(::PBench.Test.events.len() == order.len());
        ::PBench.Test.terminalCalls += 1;
        ::PBench.Completion.LifeTime = ::PBench.Test.now;
    }
};
local reset = function() {
    ::PBench.Progress.Reset();
    ::PBench.Test.events = [];
    ::PBench.Test.states = {};
    ::PBench.Test.terminalCalls = 0;
    ::PBench.Completion.LifeTime = null;
};
local register = function(id, index, expr) {
    ::PBench.Progress.RegisterSpec({id = id, index = index, predicates = expr});
};

// Jump over a false checkpoint, preserve earlier time, share current effort.
reset();
register("entered", 1, ["entrance", "True"]);
register("middle", 2, ["middle", "True"]);
register("later", 3, ["later", "True"]);
register("exit", 4, ["exit", "True"]);
::PBench.Test.now = 2.0;
::PBench.Test.states.entrance <- true;
::PBench.Progress.Tick();
::PBench.Test.now = 10.0;
::PBench.Test.states.later <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 3);
assert(::PBench.Test.events[0].time == 2.0);
assert(::PBench.Test.events[1].time == 10.0);
assert(::PBench.Test.events[2].time == 10.0);
assert(::PBench.Test.events[2].extra.find("\"skipped_progress_ids\":[\"2\"]") != null);
assert(::PBench.Test.events[1].extra.find("\"progress_id\":\"2\"") != null);
assert(::PBench.Test.events[1].extra.find("\"path_integral\":42") != null);
assert(::PBench.Progress.Predicate.IsDone("progress", "middle"));
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 3);
::PBench.Test.states.exit <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.terminalCalls == 1);
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 4);

// A false explicit dependency blocks the otherwise true later condition.
reset();
register("first", 1, ["first", "True"]);
register("second", 2, ["and", ["progress", "IsDone", "first"], ["second", "True"]]);
::PBench.Test.states.second <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 0);
::PBench.Test.states.first <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 2); // Dependency resolves in this tick.
assert(::PBench.Test.terminalCalls == 1);

// A credited checkpoint satisfies a later explicit dependency in the same tick.
reset();
register("first", 1, ["first", "True"]);
register("jump", 2, ["jump", "True"]);
register("dependent", 3, ["and", ["progress", "IsDone", "first"], ["last", "True"]]);
::PBench.Test.states.jump <- true;
::PBench.Test.states.last <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 3);
assert(::PBench.Test.terminalCalls == 1);

// Temporal children are sampled even when their checkpoint cannot yet fire.
reset();
register("first", 1, ["first", "True"]);
register("timed", 2, ["and", ["progress", "IsDone", "first"], ["for", 2.0, ["held", "True"]]]);
::PBench.Test.states.held <- true;
::PBench.Test.now = 20.0;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 0);
::PBench.Test.now = 22.0;
::PBench.Test.states.first <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 2);

// Death/reload resets credited IsDone latches and temporal history.
::PBench.Progress.Reset(false);
::PBench.Completion.LifeTime = null;
::PBench.Test.events = [];
::PBench.Test.states.first = false;
::PBench.Progress.Tick();
assert(!::PBench.Progress.IsDone("first"));
assert(!::PBench.Progress.IsDone("timed"));
assert(::PBench.Test.events.len() == 0);

// Direct final checkpoint fills every event before the terminal callback.
reset();
register("first", 1, ["first", "True"]);
register("middle", 2, ["middle", "True"]);
register("exit", 3, ["exit", "True"]);
::PBench.Test.states.exit <- true;
::PBench.Progress.Tick();
assert(::PBench.Test.events.len() == 3);
assert(::PBench.Test.terminalCalls == 1);
