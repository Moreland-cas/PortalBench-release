if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Protocol" in ::PBench)) {
    ::PBench.Protocol <- {};
}
else {
    ::PBench.Protocol = {};
}

if (!("EventBegin" in ::PBench)) {
    ::PBench.EventBegin <- "__PBENCH_EVENT_JSON_BEGIN__";
}
else {
    ::PBench.EventBegin = "__PBENCH_EVENT_JSON_BEGIN__";
}
if (!("EventEnd" in ::PBench)) {
    ::PBench.EventEnd <- "__PBENCH_EVENT_JSON_END__";
}
else {
    ::PBench.EventEnd = "__PBENCH_EVENT_JSON_END__";
}

::PBench.Protocol.JsonString <- function(value) {
    if ("Json" in ::PBench && "String" in ::PBench.Json) {
        return ::PBench.Json.String(value);
    }

    if (value == null) {
        value = "";
    }
    local s = "" + value;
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
    return "\"" + out + "\"";
};

::PBench.Protocol.Now <- function(eventTime = null) {
    if (eventTime != null) {
        return eventTime;
    }
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.Protocol.PrintEventJson <- function(json) {
    printl(::PBench.EventBegin + json + ::PBench.EventEnd);
};

::PBench.Protocol.PrintEvent <- function(
    eventType,
    extraJson = "",
    life_time = null) {
    local json = "{";
    json += "\"event_type\":" + ::PBench.Protocol.JsonString(eventType);
    json += ",\"life_time\":" + ::PBench.Protocol.Now(life_time);
    if (extraJson != null && extraJson != "") {
        json += "," + extraJson;
    }
    json += "}";
    ::PBench.Protocol.PrintEventJson(json);
};

::PBench.rawset("PrintEventJson", function(json) {
    ::PBench.Protocol.PrintEventJson(json);
});

::PBench.rawset("PrintEvent", function(
    eventType,
    extraJson = "",
    life_time = null) {
    ::PBench.Protocol.PrintEvent(eventType, extraJson, life_time);
});
