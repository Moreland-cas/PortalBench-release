printl("********** PBench Runtime **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Runtime" in ::PBench)) {
    ::PBench.Runtime <- {};
}
else {
    if ("StopTimeLimitLoop" in ::PBench.Runtime) {
        ::PBench.Runtime.StopTimeLimitLoop();
    }
    ::PBench.Runtime = {};
}

::PBench.Runtime.MapId <- "";
::PBench.Runtime.StartTime <- null;
::PBench.Runtime.DebugEvents <- false;
::PBench.Runtime.FinishedLifePlayTime <- 0.0;
::PBench.Runtime.TimeLimitSeconds <- 300.0;
::PBench.Runtime.TimeLimitDone <- false;
::PBench.Runtime.TimeLimitTimer <- null;
::PBench.Runtime.TimeLimitInterval <- 0.1;
::PBench.Runtime.TickCount <- 0;

::PBench.Runtime.Now <- function() {
    if ("Completion" in ::PBench && ::PBench.Completion.LifeTime != null) {
        return ::PBench.Completion.LifeTime;
    }
    if (::PBench.Runtime.StartTime == null) {
        return 0.0;
    }
    return Time() - ::PBench.Runtime.StartTime;
};

::PBench.Runtime.ResetAll <- function(mapId = "") {
    if ("Completion" in ::PBench) ::PBench.Completion.Reset(true);
    ::PBench.Runtime.MapId = mapId;
    ::PBench.Runtime.StartTime = null;
    ::PBench.Runtime.FinishedLifePlayTime = 0.0;
    ::PBench.Runtime.TimeLimitDone = false;
    ::PBench.Runtime.TickCount = 0;
    ::PBench.Runtime.StopTimeLimitLoop();
    if ("Seen" in ::PBench && "Reset" in ::PBench.Seen) {
        ::PBench.Seen.Reset();
    }
    if ("Gating" in ::PBench && "Clear" in ::PBench.Gating) {
        ::PBench.Gating.Clear();
    }
    if ("Progress" in ::PBench && "Reset" in ::PBench.Progress) {
        ::PBench.Progress.Reset(true);
    }
    if ("Effort" in ::PBench && "Reset" in ::PBench.Effort) {
        ::PBench.Effort.Reset();
    }
};

::PBench.Runtime.ResetRuntime <- function() {
    if ("Completion" in ::PBench) ::PBench.Completion.Reset();
    ::PBench.Runtime.StartTime = null;
    ::PBench.Runtime.TimeLimitDone = false;
    ::PBench.Runtime.TickCount = 0;
    ::PBench.Runtime.StopTimeLimitLoop();
    if ("Progress" in ::PBench && "Reset" in ::PBench.Progress) {
        ::PBench.Progress.Reset(false);
    }
    if ("Effort" in ::PBench && "Reset" in ::PBench.Effort) {
        ::PBench.Effort.Reset();
    }
};

::PBench.Runtime.Tick <- function() {
    if ("Completion" in ::PBench && ::PBench.Completion.LifeTime != null) return false;
    if ("PoseTrace" in ::PBench) ::PBench.PoseTrace.Tick();
    if ("Effort" in ::PBench && "Tick" in ::PBench.Effort) {
        ::PBench.Effort.Tick();
    }
    if ("Volume" in ::PBench && "Tick" in ::PBench.Volume) {
        ::PBench.Volume.Tick();
    }
    if ("Seen" in ::PBench && "TickGate" in ::PBench.Seen) {
        ::PBench.Seen.TickGate();
    }
    if ("Turret" in ::PBench
        && "Output" in ::PBench.Turret
        && "Tick" in ::PBench.Turret.Output) {
        ::PBench.Turret.Output.Tick();
    }
    if ("Progress" in ::PBench && "Tick" in ::PBench.Progress) {
        ::PBench.Progress.Tick();
    }
    // Gates resample after progress so an active_when referencing
    // (progress, IsDone, id) flips in the same tick the milestone completes.
    if ("Gating" in ::PBench && "Tick" in ::PBench.Gating) {
        ::PBench.Gating.Tick();
    }
    ::PBench.Runtime.CheckTimeLimit();
    // Increment only after every runtime sampler has completed.  This makes
    // TickCount a readiness barrier rather than merely an invocation count.
    ::PBench.Runtime.TickCount += 1;
    return true;
};

::PBench.Runtime.ConsumedPlayTime <- function() {
    local total = ::PBench.Runtime.FinishedLifePlayTime;
    if (::PBench.Runtime.StartTime != null) {
        total += ::PBench.Runtime.Now();
    }
    return total;
};

::PBench.Runtime.CurrentPlayTime <- function() {
    return ::PBench.Runtime.ConsumedPlayTime();
};

::PBench.Runtime.StartLifeTimer <- function(initialPlayTime = null) {
    if (initialPlayTime != null) {
        ::PBench.Runtime.FinishedLifePlayTime = initialPlayTime;
    }
    local now = Time();
    ::PBench.Runtime.StartTime = now;
    ::PBench.Runtime.TimeLimitDone = false;
};

::PBench.Runtime.EndLifeTimer <- function() {
    // Close and stream the old life's action before its clock/world resets.
    if ("PoseTrace" in ::PBench) ::PBench.PoseTrace.EndAction();
    if (::PBench.Runtime.StartTime == null) {
        return ::PBench.Runtime.FinishedLifePlayTime;
    }
    ::PBench.Runtime.FinishedLifePlayTime += ::PBench.Runtime.Now();
    ::PBench.Runtime.StartTime = null;
    return ::PBench.Runtime.FinishedLifePlayTime;
};

::PBench.Runtime.ConfigureTimeLimit <- function(
    limitSeconds = 300.0,
    initialPlayTime = 0.0,
    startLife = true) {
    ::PBench.Runtime.TimeLimitSeconds = limitSeconds;
    ::PBench.Runtime.FinishedLifePlayTime = initialPlayTime;
    ::PBench.Runtime.TimeLimitDone = false;
    ::PBench.Runtime.StartTime = null;
    if (startLife) {
        ::PBench.Runtime.StartLifeTimer(initialPlayTime);
    }
    ::PBench.Runtime.StartTimeLimitLoop();
};

::PBench.Runtime.CheckTimeLimit <- function() {
    if ("Completion" in ::PBench && ::PBench.Completion.LifeTime != null) return false;
    if (::PBench.Runtime.TimeLimitDone) {
        return false;
    }
    if (::PBench.Runtime.TimeLimitSeconds <= 0) {
        return false;
    }
    local playTime = ::PBench.Runtime.ConsumedPlayTime();
    if (playTime < ::PBench.Runtime.TimeLimitSeconds) {
        return false;
    }

    ::PBench.Runtime.TimeLimitDone = true;
    local extra = "\"play_time\":" + playTime
        + ",\"time_limit\":" + ::PBench.Runtime.TimeLimitSeconds;
    ::PBench.PrintEvent("time_is_up", extra);
    ::PBench.Runtime.StopTimeLimitLoop();
    return true;
};

::PBench.Runtime.StopTimeLimitLoop <- function() {
    if (::PBench.Runtime.TimeLimitTimer == null) {
        return false;
    }
    try {
        ::PBench.Runtime.TimeLimitTimer.Destroy();
    }
    catch (e) {
    }
    ::PBench.Runtime.TimeLimitTimer = null;
    return true;
};

::PBench.Runtime.StartTimeLimitLoop <- function(
    interval = ::PBench.Runtime.TimeLimitInterval) {
    ::PBench.Runtime.StopTimeLimitLoop();

    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        printl("PBench runtime warning: ppmod.interval is not available; time limit uses Runtime.Tick only.");
        return false;
    }

    ::PBench.Runtime.TimeLimitInterval = interval;
    ::PBench.Runtime.TimeLimitTimer = ppmod.interval(function() {
        ::PBench.Runtime.CheckTimeLimit();
    }, interval, "pbench_runtime_time_limit");
    return true;
};

::PBench.Runtime.ToJson <- function() {
    local json = "{";
    json += "\"time\":" + ::PBench.Runtime.Now();
    json += "}";
    return json;
};

::PBench.Runtime.SessionTimeJson <- function() {
    local json = "{";
    json += "\"life_time\":" + ::PBench.Runtime.Now();
    json += ",\"life_started\":"
        + (::PBench.Runtime.StartTime == null ? "false" : "true");
    local consumedPlayTime = ::PBench.Runtime.ConsumedPlayTime();
    json += ",\"finished_life_play_time\":"
        + ::PBench.Runtime.FinishedLifePlayTime;
    json += ",\"consumed_play_time\":" + consumedPlayTime;
    json += ",\"play_time\":" + consumedPlayTime;
    json += ",\"source_time\":" + Time();
    if ("Effort" in ::PBench && "SnapshotJson" in ::PBench.Effort) {
        json += ",\"effort\":" + ::PBench.Effort.SnapshotJson();
    }
    json += "}";
    return json;
};

::PBench.Runtime.PrintJson <- function() {
    ::PBench.PrintEventJson(::PBench.Runtime.ToJson());
};

printl("PBench runtime loaded.");
printl("********** PBench Runtime **********");
