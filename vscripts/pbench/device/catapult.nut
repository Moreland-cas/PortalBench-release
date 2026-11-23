printl("********** PBench Catapult **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Catapult" in ::PBench)) {
    ::PBench.Catapult <- {};
}
else {
    ::PBench.Catapult = {};
}

::PBench.Catapult.MarkTracked <- function(catapult) {
    try {
        catapult.ValidateScriptScope();
        local scope = catapult.GetScriptScope();
        if ("PBenchCatapultTracked" in scope) {
            return false;
        }
        scope.PBenchCatapultTracked <- true;
        return true;
    }
    catch (e) {
        return false;
    }
};

::PBench.Catapult.Setup <- function(verbose = true) {
    local count = 0;
    local catapult = null;
    while ((catapult = Entities.FindByClassname(catapult, "trigger_catapult")) != null) {
        if (!::PBench.Catapult.MarkTracked(catapult)) {
            continue;
        }
        try {
            ::ppmod.addscript(catapult, "OnCatapulted", function():(catapult) {
                ::PBench.Device.PrintOutputEvent(
                    "faith_plate", "OnCatapulted", catapult);
            });
            count += 1;
        }
        catch (e) {
            printl("PBench catapult warning: failed to connect output: " + e);
        }
    }
    if (verbose) {
        printl("PBench catapult event tracking connected: " + count);
    }
    return count;
};

::PBench.Catapult.Setup();

printl("PBench catapult loaded.");
printl("********** PBench Catapult **********");
