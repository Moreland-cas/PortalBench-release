printl("********** PBench Effort **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("Effort" in ::PBench)) {
    ::PBench.Effort <- {};
}
else {
    ::PBench.Effort = {};
}

::PBench.Effort.Enabled <- true;
::PBench.Effort.SampleHz <- 30.0;
::PBench.Effort.DebugPrint <- false;
::PBench.Effort.DebugPrintInterval <- 1.0;

::PBench.Effort.BodyPath <- 0.0;
::PBench.Effort.PositionDeltaPath <- 0.0;
::PBench.Effort.LastSpeed <- null;
::PBench.Effort.MissingIntervalSeconds <- 0.0;
::PBench.Effort.ViewYawAbs <- 0.0;
::PBench.Effort.ViewPitchAbs <- 0.0;
::PBench.Effort.SampleCount <- 0;
::PBench.Effort.ValidSampleCount <- 0;
::PBench.Effort.LastSampleTime <- null;
::PBench.Effort.LastDebugPrintTime <- null;
::PBench.Effort.LastBodyPos <- null;
::PBench.Effort.LastAngles <- null;
::PBench.Effort.CurrentBodyPos <- null;
::PBench.Effort.CurrentAngles <- null;

::PBench.Effort.Now <- function() {
    if ("Runtime" in ::PBench && "Now" in ::PBench.Runtime) {
        return ::PBench.Runtime.Now();
    }
    return Time();
};

::PBench.Effort.Reset <- function() {
    ::PBench.Effort.BodyPath = 0.0;
    ::PBench.Effort.PositionDeltaPath = 0.0;
    ::PBench.Effort.LastSpeed = null;
    ::PBench.Effort.MissingIntervalSeconds = 0.0;
    ::PBench.Effort.ViewYawAbs = 0.0;
    ::PBench.Effort.ViewPitchAbs = 0.0;
    ::PBench.Effort.SampleCount = 0;
    ::PBench.Effort.ValidSampleCount = 0;
    ::PBench.Effort.LastSampleTime = null;
    ::PBench.Effort.LastDebugPrintTime = null;
    ::PBench.Effort.LastBodyPos = null;
    ::PBench.Effort.LastAngles = null;
    ::PBench.Effort.CurrentBodyPos = null;
    ::PBench.Effort.CurrentAngles = null;
};

::PBench.Effort.CopyVector <- function(vec) {
    if (vec == null) {
        return null;
    }
    return Vector(vec.x, vec.y, vec.z);
};

::PBench.Effort.VectorDistance <- function(a, b) {
    if (a == null || b == null) {
        return 0.0;
    }
    local d = a - b;
    return sqrt(d.Dot(d));
};

::PBench.Effort.Abs <- function(value) {
    if (value < 0.0) {
        return -value;
    }
    return value;
};

::PBench.Effort.NormalizeAngleDelta <- function(nowValue, prevValue) {
    local d = nowValue - prevValue;
    while (d > 180.0) {
        d -= 360.0;
    }
    while (d < -180.0) {
        d += 360.0;
    }
    return d;
};

::PBench.Effort.GetPlayer <- function() {
    if ("Player" in ::PBench && "Get" in ::PBench.Player) {
        return ::PBench.Player.Get();
    }
    try {
        return Entities.FindByClassname(null, "player");
    }
    catch (e) {
    }
    return null;
};

::PBench.Effort.ReadSample <- function() {
    local playerEnt = ::PBench.Effort.GetPlayer();
    if (playerEnt == null || !("Entity" in ::PBench) || !("PlayerView" in ::PBench)) {
        return null;
    }

    local bodyPos = ::PBench.Entity.GetOrigin(playerEnt);
    local view = ::PBench.PlayerView.GetSnapshot(playerEnt);
    local angles = view == null ? null : view.angles;
    local velocity = null;
    try { velocity = playerEnt.GetVelocity(); } catch (e) {}

    if (bodyPos == null || angles == null || velocity == null) {
        return null;
    }

    return {
        body_pos = ::PBench.Effort.CopyVector(bodyPos),
        angles = ::PBench.Effort.CopyVector(angles),
        speed = sqrt(velocity.Dot(velocity))
    };
};

::PBench.Effort.Sample <- function(force = false) {
    if (!::PBench.Effort.Enabled) {
        return false;
    }

    local now = ::PBench.Effort.Now();
    local interval = 1.0 / ::PBench.Effort.SampleHz;
    local elapsed = ::PBench.Effort.LastSampleTime == null
        ? 0.0 : now - ::PBench.Effort.LastSampleTime;
    // Reading another snapshot at the same paused tick adds no movement.
    if (::PBench.Effort.LastSampleTime != null && elapsed <= 0.0) return false;
    if (!force
        && ::PBench.Effort.LastSampleTime != null
        && now - ::PBench.Effort.LastSampleTime < interval) {
        return false;
    }

    local sample = ::PBench.Effort.ReadSample();
    ::PBench.Effort.SampleCount += 1;
    ::PBench.Effort.LastSampleTime = now;
    if (sample == null) {
        ::PBench.Effort.MissingIntervalSeconds += elapsed;
        ::PBench.Effort.LastSpeed = null;
        ::PBench.Effort.LastBodyPos = null;
        ::PBench.Effort.LastAngles = null;
        return false;
    }

    ::PBench.Effort.CurrentBodyPos = sample.body_pos;
    ::PBench.Effort.CurrentAngles = sample.angles;

    if (::PBench.Effort.LastBodyPos != null
        && ::PBench.Effort.LastAngles != null) {
        local bodyDelta = ::PBench.Effort.VectorDistance(
            sample.body_pos,
            ::PBench.Effort.LastBodyPos);
        local dyaw = ::PBench.Effort.NormalizeAngleDelta(
            sample.angles.y,
            ::PBench.Effort.LastAngles.y);
        local dpitch = sample.angles.x - ::PBench.Effort.LastAngles.x;

        // Speed integral measures physical travel without a portal's coordinate jump.
        ::PBench.Effort.BodyPath += 0.5 * (::PBench.Effort.LastSpeed + sample.speed) * elapsed;
        ::PBench.Effort.PositionDeltaPath += bodyDelta;
        ::PBench.Effort.ViewYawAbs += ::PBench.Effort.Abs(dyaw);
        ::PBench.Effort.ViewPitchAbs += ::PBench.Effort.Abs(dpitch);
    }
    else if (::PBench.Effort.SampleCount > 1) {
        ::PBench.Effort.MissingIntervalSeconds += elapsed;
    }

    ::PBench.Effort.LastBodyPos = sample.body_pos;
    ::PBench.Effort.LastAngles = sample.angles;
    ::PBench.Effort.LastSpeed = sample.speed;
    ::PBench.Effort.ValidSampleCount += 1;
    return true;
};

::PBench.Effort.VectorText <- function(vec) {
    if ("Entity" in ::PBench && "VectorStr" in ::PBench.Entity) {
        return ::PBench.Entity.VectorStr(vec);
    }
    if (vec == null) {
        return "null";
    }
    return "[" + vec.x + "," + vec.y + "," + vec.z + "]";
};

::PBench.Effort.DebugPrintLine <- function() {
    local angles = ::PBench.Effort.CurrentAngles;
    local angleText = "null";
    if (angles != null) {
        angleText = "[" + angles.x + "," + angles.y + "]";
    }
    printl("PBench effort pos="
        + ::PBench.Effort.VectorText(::PBench.Effort.CurrentBodyPos)
        + " angle=" + angleText
        + " path_integral=" + ::PBench.Effort.BodyPath
        + " yaw_integral=" + ::PBench.Effort.ViewYawAbs
        + " pitch_integral=" + ::PBench.Effort.ViewPitchAbs);
};

::PBench.Effort.MaybeDebugPrint <- function() {
    if (!::PBench.Effort.DebugPrint) {
        return;
    }
    local now = ::PBench.Effort.Now();
    if (::PBench.Effort.LastDebugPrintTime != null
        && now - ::PBench.Effort.LastDebugPrintTime
            < ::PBench.Effort.DebugPrintInterval) {
        return;
    }
    ::PBench.Effort.LastDebugPrintTime = now;
    ::PBench.Effort.DebugPrintLine();
};

::PBench.Effort.Tick <- function() {
    if (::PBench.Effort.Sample(false)) {
        ::PBench.Effort.MaybeDebugPrint();
    }
};

::PBench.Effort.SnapshotJson <- function() {
    ::PBench.Effort.Sample(true);
    local json = "{";
    json += "\"version\":\"velocity_trapezoid_v2\",";
    json += "\"sample_hz\":" + ::PBench.Effort.SampleHz;
    json += ",\"path_integral\":" + ::PBench.Effort.BodyPath;
    json += ",\"yaw_integral\":" + ::PBench.Effort.ViewYawAbs;
    json += ",\"pitch_integral\":" + ::PBench.Effort.ViewPitchAbs;
    json += ",\"position_delta_integral\":" + ::PBench.Effort.PositionDeltaPath;
    json += ",\"missing_interval_seconds\":" + ::PBench.Effort.MissingIntervalSeconds;
    json += ",\"sample_count\":" + ::PBench.Effort.SampleCount;
    json += ",\"valid_sample_count\":" + ::PBench.Effort.ValidSampleCount;
    json += "}";
    return json;
};

::PBench.Effort.EventExtraJson <- function() {
    if (!::PBench.Effort.Enabled) {
        return "";
    }
    return "\"effort\":" + ::PBench.Effort.SnapshotJson();
};

printl("PBench effort loaded.");
printl("********** PBench Effort **********");
