if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Log" in ::PBench)) {
    ::PBench.Log <- {};
}
else {
    ::PBench.Log = {};
}

if (!("Json" in ::PBench)) {
    ::PBench.Json <- {};
}
else {
    ::PBench.Json = {};
}

if (!("Util" in ::PBench)) {
    ::PBench.Util <- {};
}
else {
    ::PBench.Util = {};
}

::PBench.Log.Levels <- {
    error = 0,
    warn = 1,
    info = 2,
    debug = 3
};
::PBench.Log.Level <- "warn";

::PBench.Log.SetLevel <- function(level) {
    if (level in ::PBench.Log.Levels) {
        ::PBench.Log.Level = level;
        return true;
    }
    return false;
};

::PBench.Log.Enabled <- function(level) {
    local current = ::PBench.Log.Levels.warn;
    if (::PBench.Log.Level in ::PBench.Log.Levels) {
        current = ::PBench.Log.Levels[::PBench.Log.Level];
    }
    local requested = ::PBench.Log.Levels.info;
    if (level in ::PBench.Log.Levels) {
        requested = ::PBench.Log.Levels[level];
    }
    return requested <= current;
};

::PBench.Log.Write <- function(level, message) {
    if (::PBench.Log.Enabled(level)) {
        printl("PBench " + level + ": " + message);
    }
};

::PBench.Log.Error <- function(message) {
    ::PBench.Log.Write("error", message);
};

::PBench.Log.Warn <- function(message) {
    ::PBench.Log.Write("warn", message);
};

::PBench.Log.Info <- function(message) {
    ::PBench.Log.Write("info", message);
};

::PBench.Log.Debug <- function(message) {
    ::PBench.Log.Write("debug", message);
};

::PBench.Json.Str <- function(value) {
    if (value == null) {
        return "";
    }
    return "" + value;
};

::PBench.Json.Escape <- function(value) {
    local s = ::PBench.Json.Str(value);
    local out = "";
    for (local i = 0; i < s.len(); i += 1) {
        local ch = s.slice(i, i + 1);
        if (ch == "\\") {
            out += "\\\\";
        }
        else if (ch == "\"") {
            out += "\\\"";
        }
        else if (ch == "\n") {
            out += "\\n";
        }
        else if (ch == "\r") {
            out += "\\r";
        }
        else if (ch == "\t") {
            out += "\\t";
        }
        else {
            out += ch;
        }
    }
    return out;
};

::PBench.Json.String <- function(value) {
    return "\"" + ::PBench.Json.Escape(value) + "\"";
};

::PBench.Json.Vector <- function(vec) {
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

if (!("EventBegin" in ::PBench)) {
    ::PBench.EventBegin <- "__PBENCH_EVENT_JSON_BEGIN__";
}
if (!("EventEnd" in ::PBench)) {
    ::PBench.EventEnd <- "__PBENCH_EVENT_JSON_END__";
}

if (!("PrintEventJson" in ::PBench)) {
    ::PBench.PrintEventJson <- function(json) {
        printl(::PBench.EventBegin + json + ::PBench.EventEnd);
    };
}

if (!("PrintEvent" in ::PBench)) {
    ::PBench.PrintEvent <- function(
        eventType,
        extraJson = "",
        life_time = null) {
        local timeValue = life_time;
        if (timeValue == null) {
            if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
                timeValue = ::PBench.Runtime.Now();
            }
            else {
                timeValue = Time();
            }
        }

        local json = "{";
        json += "\"event_type\":" + ::PBench.Json.String(eventType);
        json += ",\"life_time\":" + timeValue;
        if (extraJson != null && extraJson != "") {
            json += "," + extraJson;
        }
        json += "}";
        ::PBench.PrintEventJson(json);
    };
}

::PBench.Json.NullableString <- function(value) {
    if (value == null || value == "") {
        return "null";
    }
    return ::PBench.Json.String(value);
};

::PBench.Util.StringContains <- function(value, part) {
    if (value == null || part == null) {
        return false;
    }

    local s = "" + value;
    local p = "" + part;
    return s.find(p) != null;
};

::PBench.Util.StringContainsAny <- function(value, parts) {
    if (value == null || parts == null) {
        return false;
    }

    foreach (part in parts) {
        if (::PBench.Util.StringContains(value, part)) {
            return true;
        }
    }
    return false;
};

::PBench.CoreLoaded <- true;
