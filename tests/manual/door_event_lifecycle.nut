// Run with script_execute after copying this file into the game's vscripts.
// Uses isolated tables and fake entities; restores every replaced root value.
// Does not move the player, open doors, advance time, or emit benchmark events.
local root = getroottable();
local savedPBench = root.PBench;
local savedEntities = root.Entities;
local hadLedger = "PBenchDoorEvents" in root;
local savedLedger = hadLedger ? root.PBenchDoorEvents : null;
local failure = null;
try {
    root.PBench = {};
    root.rawset("PBenchDoorEvents", { States = {} });
    // The first scan has no entities, matching mapspawn's early lifecycle.
    local doors = [];
    root.Entities = {
        FindByClassname = function(previous, classname):(doors) {
            if (doors.len() == 0) return null;
            if (previous == null) return doors[0];
            foreach (i, door in doors) {
                if (door == previous) return i + 1 < doors.len() ? doors[i + 1] : null;
            }
            return null;
        }
    };
    local makeDoor = function(index) {
        return {
            index = index, scope = {}, hooks = {},
            entindex = function() { return this.index; },
            GetClassname = function() { return "prop_testchamber_door"; },
            GetName = function() { return "@entrance_airlock_door"; },
            ValidateScriptScope = function() {},
            GetScriptScope = function() { return this.scope; },
            __KeyValueFromString = function(key, value) { this.hooks.rawset(key, value); }
        };
    };
    IncludeScript("pbench/lib/door_events", root);
    assert(PBenchDoorEvents.Setup() == 0);
    local a = makeDoor(30), b = makeDoor(90);
    doors.extend([a, b]);
    assert(PBenchDoorEvents.Setup() == 2);
    assert(PBenchDoorEvents.Setup() == 0);
    assert(a.hooks.len() == 4 && b.hooks.len() == 4);
    // Check the actual Source I/O field encoding, including its ESC separator.
    assert(a.hooks.OnFullyOpen == "worldspawn\x1BRunScriptCode\x1BPBenchDoorEvents.Record(caller,\"OnFullyOpen\")\x1B" + "0\x1B-1");
    PBenchDoorEvents.Record(a, "OnOpen");
    PBenchDoorEvents.Record(a, "OnFullyOpen");
    PBenchDoorEvents.Record(b, "OnClose");
    // Bootstrap loads the device after the native startup outputs have fired.
    IncludeScript("pbench/device/registry", root);
    IncludeScript("pbench/device/door", root);
    assert(PBench.Door.Predicate.IsFullyOpen(a));
    assert(!PBench.Door.Predicate.IsFullyOpen(b));
    assert(PBench.Door.Predicate.IsClosing(b));
    PBench.Device.ResetEntityStates();
    assert(PBench.Door.Predicate.IsFullyOpen(a));
    assert(PBench.Door.Predicate.IsClosing(b));
    // Module reload must keep both the ledger and per-instance pass flags.
    PBench.Door.SetEntityValueByEnt(a, "player_passed", true);
    IncludeScript("pbench/device/door", root);
    assert(PBench.Door.Predicate.IsFullyOpen(a));
    assert(PBench.Door.Predicate.HasPlayerPassed(a));
    assert(!PBench.Door.Predicate.HasPlayerPassed(b));
    PBenchDoorEvents.Record(a, "OnClose");
    assert(!PBench.Door.Predicate.IsFullyOpen(a));
    assert(PBench.Door.Predicate.IsClosing(a));
    // Do not dispatch benchmark callbacks while exercising closed/open edges.
    PBench.Door.Output = {};
    PBenchDoorEvents.Record(a, "OnFullyClosed");
    assert(PBench.Door.Predicate.IsFullyClosed(a));
    PBenchDoorEvents.Record(a, "OnOpen");
    assert(PBench.Door.Predicate.IsOpening(a));
    assert(!PBench.Door.Predicate.IsFullyClosed(a));
    assert(PBenchDoorEvents.States[30].event_count == 5);
    // Index reuse cannot inherit the removed entity's state.
    local replacement = makeDoor(30);
    assert(!PBench.Door.IsStateKnown(replacement));
    assert(!PBench.Door.Predicate.HasPlayerPassed(replacement));
}
catch (e) { failure = e; }
root.PBench = savedPBench;
root.Entities = savedEntities;
if (hadLedger) root.PBenchDoorEvents = savedLedger;
else root.rawdelete("PBenchDoorEvents");
if (failure != null) throw failure;
printl("PBENCH_DOOR_EVENT_LIFECYCLE_PASS");
