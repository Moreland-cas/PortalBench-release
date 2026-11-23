// Continue progress_checkpoints.nut with the actual completion.nut loaded.
::PBench.Progress.Reset();
::PBench.Test.events = [];
::PBench.Test.states = {};
::PBench.Test.now = 100.0;
::PBench.Test.rawTerminal <- null;
::PBench.Runtime.MapId <- "test-map";
::PBench.Effort.Tick <- function() {};
::PBench.Effort.SnapshotJson <- function() { return "{}"; };
::PBench.Json.NullableString <- function(value) {
    return value == null ? "null" : ::PBench.Json.String(value);
};
::PBench.PrintEventJson <- function(value) { ::PBench.Test.rawTerminal = value; };
::PBench.Completion.Enabled = true;
::PBench.Completion.RegisterEntity({name = "exit_door", classname = "prop_testchamber_door",
    targetname = "exit", entity_index = 7});
foreach (index in [1, 2, 3]) {
    ::PBench.Progress.RegisterSpec({id = "" + index, index = index,
        predicates = ["never", "True"]});
}
local door = {GetName = function() { return "exit"; }, entindex = function() { return 7; }};
// All authored predicates are false. The exit itself must still grant full credit.
assert(::PBench.Completion.OnDoorPass(door));
assert(::PBench.Test.events.len() == 3);
foreach (index in [1, 2, 3]) assert(::PBench.Progress.IsDone("" + index));
foreach (event in ::PBench.Test.events) assert(event.time == 100.0);
assert(::PBench.Test.events[2].extra.find("\"skipped_progress_ids\":[\"1\",\"2\",\"3\"]") != null);
assert(::PBench.Test.rawTerminal.find("\"progress_ids\":[\"1\",\"2\",\"3\"]") != null);
assert(::PBench.Test.rawTerminal.find("\"settlement_error\":null") != null);
assert(!::PBench.Completion.OnDoorPass(door));
assert(::PBench.Test.events.len() == 3);
