// Lightweight execution-only self-pose telemetry. Never captures RGB or traces objects.
if (!("PoseTrace" in ::PBench)) ::PBench.PoseTrace <- {};
else ::PBench.PoseTrace = {};

::PBench.PoseTrace.RoundId <- "";
::PBench.PoseTrace.ActionIndex <- -1;
::PBench.PoseTrace.LifeId <- 0;
::PBench.PoseTrace.Active <- false;
::PBench.PoseTrace.CapturePose <- false;
::PBench.PoseTrace.NextSample <- 0.0;

::PBench.PoseTrace.Emit <- function(phase) {
    // Read time and pose in the same VM invocation. A failed pose read does
    // not discard the actual action boundary time or invent a replacement.
    local lifeTime = ::PBench.Runtime.Now();
    local poseJson = "null";
    if (::PBench.PoseTrace.CapturePose) {
        try {
            local player = ::PBench.Player.Get();
            local eye = ::PBench.PlayerView.GetEyePosition(player);
            local basis = ::PBench.PlayerView.GetBasis(player);
            if (eye != null && basis != null) {
                poseJson = "{\"position\":" + ::PBench.Json.Vector(eye)
                    + ",\"forward\":" + ::PBench.Json.Vector(basis.forward)
                    + ",\"up\":" + ::PBench.Json.Vector(basis.up) + "}";
            }
        } catch (e) {}
    }
    local extra = "\"round_id\":" + ::PBench.Json.String(::PBench.PoseTrace.RoundId)
        + ",\"action_index\":" + ::PBench.PoseTrace.ActionIndex
        + ",\"life_id\":" + ::PBench.PoseTrace.LifeId
        + ",\"phase\":" + ::PBench.Json.String(phase)
        + ",\"camera_pose\":" + poseJson;
    ::PBench.PrintEvent("execution_pose", extra, lifeTime);
};

::PBench.PoseTrace.BeginAction <- function(roundId, actionIndex, lifeId, capturePose) {
    if (::PBench.PoseTrace.RoundId != roundId) {
        ::PBench.PoseTrace.RoundId = roundId;
        ::PBench.PoseTrace.NextSample = Time() + 1.0;
    }
    ::PBench.PoseTrace.ActionIndex = actionIndex;
    ::PBench.PoseTrace.LifeId = lifeId;
    ::PBench.PoseTrace.CapturePose = capturePose;
    ::PBench.PoseTrace.Active = true;
    ::PBench.PoseTrace.Emit("start");
};

::PBench.PoseTrace.EndAction <- function() {
    if (!::PBench.PoseTrace.Active) return;
    ::PBench.PoseTrace.Emit("end");
    ::PBench.PoseTrace.Active = false;
};

::PBench.PoseTrace.Tick <- function() {
    if (!::PBench.PoseTrace.Active || !::PBench.PoseTrace.CapturePose) return;
    local now = Time();
    if (now < ::PBench.PoseTrace.NextSample) return;
    ::PBench.PoseTrace.Emit("sample");
    // Missed ticks remain gaps: do not backfill samples at fictional times.
    ::PBench.PoseTrace.NextSample +=
        (floor(now - ::PBench.PoseTrace.NextSample) + 1.0);
};
