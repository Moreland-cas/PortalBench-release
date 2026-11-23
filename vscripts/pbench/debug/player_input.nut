printl("********** PBench Player Input Debug **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("InputDebug" in ::PBench)) {
    ::PBench.InputDebug <- {};
}
else {
    ::PBench.InputDebug = {};
}

::PBench.InputDebug.PlayerTracker <- null;
::PBench.InputDebug.Enabled <- false;
::PBench.InputDebug.BindDefaultKeys <- true;

::PBench.InputDebug.Print <- function(action, phase) {
    printl("PBench input: " + action + " " + phase + " t=" + Time());
};

::PBench.InputDebug.BindInput <- function(tracker, command, label) {
    tracker.oninput("+" + command, function():(label) {
        ::PBench.InputDebug.Print(label, "pressed");
    });
    tracker.oninput("-" + command, function():(label) {
        ::PBench.InputDebug.Print(label, "released");
    });
};

::PBench.InputDebug.Console <- function(command) {
    if (!("SendToConsole" in getroottable())) {
        printl("PBench input debug warning: SendToConsole is not available.");
        return false;
    }
    try {
        SendToConsole(command);
        return true;
    }
    catch (e) {
        printl("PBench input debug warning: console command failed: " + e);
        return false;
    }
};

::PBench.InputDebug.InstallDefaultKeyBinds <- function() {
    ::PBench.InputDebug.Console(
        "alias +pbench_use \"script PBench.InputDebug.Print(\\\"use\\\", \\\"pressed\\\"); +use\"");
    ::PBench.InputDebug.Console(
        "alias -pbench_use \"script PBench.InputDebug.Print(\\\"use\\\", \\\"released\\\"); -use\"");
    ::PBench.InputDebug.Console("bind e +pbench_use");

    ::PBench.InputDebug.Console(
        "alias pbench_zoom \"script PBench.InputDebug.Print(\\\"zoom\\\", \\\"toggle\\\"); toggle_zoom\"");
    ::PBench.InputDebug.Console("bind mouse3 pbench_zoom");

    printl("PBench input debug installed default binds for e and mouse3.");
};

::PBench.InputDebug.Start <- function() {
    if (!("ppmod" in getroottable()) || !("player" in ppmod)) {
        printl("PBench input debug error: ppmod.player is not loaded. Run script_execute pbench/bootstrap first.");
        return false;
    }

    local playerEnt = null;
    try {
        playerEnt = Entities.FindByClassname(null, "player");
    }
    catch (e) {
        playerEnt = null;
    }

    if (playerEnt == null) {
        printl("PBench input debug error: player entity not found.");
        return false;
    }

    local tracker = null;
    try {
        tracker = ppmod.player(playerEnt);
    }
    catch (e2) {
        printl("PBench input debug error: failed to create ppmod.player: " + e2);
        return false;
    }

    ::PBench.InputDebug.PlayerTracker = tracker;
    ::PBench.InputDebug.Enabled = true;

    ::PBench.InputDebug.BindInput(tracker, "attack", "shoot_primary");
    ::PBench.InputDebug.BindInput(tracker, "attack2", "shoot_secondary");
    ::PBench.InputDebug.BindInput(tracker, "jump", "jump_attempt");
    ::PBench.InputDebug.BindInput(tracker, "duck", "duck");
    ::PBench.InputDebug.BindInput(tracker, "forward", "forward");
    ::PBench.InputDebug.BindInput(tracker, "back", "back");
    ::PBench.InputDebug.BindInput(tracker, "moveleft", "moveleft");
    ::PBench.InputDebug.BindInput(tracker, "moveright", "moveright");

    tracker.onjump(function() {
        ::PBench.InputDebug.Print("jump", "fired");
    });
    tracker.onduck(function() {
        ::PBench.InputDebug.Print("duck", "fired");
    });
    tracker.onunduck(function() {
        ::PBench.InputDebug.Print("unduck", "fired");
    });

    if (::PBench.InputDebug.BindDefaultKeys) {
        ::PBench.InputDebug.InstallDefaultKeyBinds();
    }

    printl("PBench input debug started.");
    return true;
};

::PBench.InputDebug.Start();

printl("********** PBench Player Input Debug **********");
