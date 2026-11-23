printl("********** PBench Player Death **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}
if (!("PlayerDeath" in ::PBench)) {
    ::PBench.PlayerDeath <- {};
}
if (!("State" in ::PBench.PlayerDeath)) {
    ::PBench.PlayerDeath.State <- {
        setupRetryTimer = null,
        setupRetryInterval = 0.25
    };
}

::PBench.PlayerDeath.OnPCaptureDeath <- function(playerEnt = null) {
    if ("Completion" in ::PBench && ::PBench.Completion.LifeTime != null) return;
    if ("Portal" in ::PBench && "DeactivateAll" in ::PBench.Portal) {
        ::PBench.Portal.DeactivateAll();
    }
    if (playerEnt == null) {
        playerEnt = ::PBench.Player.Get();
    }
    local lifeTime = null;
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        lifeTime = ::PBench.Runtime.Now();
    }
    local extra = "";
    if ("Effort" in ::PBench && "EventExtraJson" in ::PBench.Effort) {
        extra = ::PBench.Effort.EventExtraJson();
    }
    if ("Runtime" in ::PBench && "EndLifeTimer" in ::PBench.Runtime) {
        ::PBench.Runtime.EndLifeTimer();
    }
    ::PBench.PrintEvent("player_death", extra, lifeTime);
};

::PBench.PlayerDeath.InstallPCaptureHook <- function(verbose = true) {
    if (!("OnPlayerDeath" in getroottable())) {
        if (verbose) {
            printl("PBench player death warning: PCapture OnPlayerDeath hook not found.");
        }
        return false;
    }
    if (!("PBenchPlayerDeathOriginalOnPlayerDeath" in getroottable())) {
        ::PBenchPlayerDeathOriginalOnPlayerDeath <- ::OnPlayerDeath;
    }

    ::OnPlayerDeath = function(playerEnt) {
        try {
            ::PBenchPlayerDeathOriginalOnPlayerDeath(playerEnt);
        }
        catch (e) {
            printl("PBench player death warning: original OnPlayerDeath failed: " + e);
        }
        ::PBench.PlayerDeath.OnPCaptureDeath(playerEnt);
    };
    if (verbose) {
        printl("PBench player death: PCapture OnPlayerDeath hook installed.");
    }
    return true;
};

::PBench.PlayerDeath.StopSetupRetry <- function() {
    local timer = ::PBench.PlayerDeath.State.setupRetryTimer;
    if (timer == null) {
        return false;
    }
    try {
        timer.Destroy();
    }
    catch (e) {
    }
    ::PBench.PlayerDeath.State.setupRetryTimer = null;
    return true;
};

::PBench.PlayerDeath.StartSetupRetry <- function(verbose = true) {
    if (::PBench.PlayerDeath.State.setupRetryTimer != null) {
        return true;
    }
    if (!("ppmod" in getroottable()) || !("interval" in ppmod)) {
        return false;
    }
    ::PBench.PlayerDeath.State.setupRetryTimer = ppmod.interval(function() {
        ::PBench.PlayerDeath.Setup(false);
    }, ::PBench.PlayerDeath.State.setupRetryInterval, "pbench_player_death_setup_retry");
    if (verbose) {
        printl("PBench player death warning: player entity not found; setup retry scheduled.");
    }
    return true;
};

::PBench.PlayerDeath.Setup <- function(verbose = true) {
    if (::PBench.Player.Get() == null) {
        if (!::PBench.PlayerDeath.StartSetupRetry(verbose) && verbose) {
            printl("PBench player death warning: player entity not found.");
        }
        return 0;
    }
    local wasRetrying = ::PBench.PlayerDeath.State.setupRetryTimer != null;
    ::PBench.PlayerDeath.StopSetupRetry();
    local connections = ::PBench.PlayerDeath.InstallPCaptureHook(verbose) ? 1 : 0;
    if (wasRetrying) {
        printl("PBench player death: hook installed after player entity became available.");
    }
    return connections;
};

::PBench.PlayerDeathLoaded <- true;

printl("********** PBench Player Death **********");
