printl("********** PBench MapEntity **********");

if (!("PBench" in getroottable())) {
    ::PBench <- {};
}

if (!("MapEntity" in ::PBench)) {
    ::PBench.MapEntity <- {};
}
else {
    local generation = "Generation" in ::PBench.MapEntity ? ::PBench.MapEntity.Generation : 0;
    ::PBench.MapEntity = {};
    ::PBench.MapEntity.Generation <- generation;
}

if (!("Generation" in ::PBench.MapEntity)) ::PBench.MapEntity.Generation <- 0;
::PBench.MapEntity.Generation += 1;
::PBench.MapEntity.Classes <- {};
::PBench.MapEntity.Categories <- {};
::PBench.MapEntity.Records <- {};
::PBench.MapEntity.Epoch <- null;
::PBench.MapEntity.ResolveRetryInterval <- 0.5;
::PBench.MapEntity.RegistrationError <- "";
::PBench.MapEntity.Geometry <- {};
::PBench.MapEntity.GeometryRevision <- 0;

::PBench.MapEntity.Reset <- function() {
    ::PBench.MapEntity.Classes = {};
    ::PBench.MapEntity.Categories = {};
    ::PBench.MapEntity.Records = {};
    ::PBench.MapEntity.Epoch = null;
    ::PBench.MapEntity.RegistrationError = "";
    ::PBench.MapEntity.Generation += 1;
    ::PBench.MapEntity.Geometry = {};
    ::PBench.MapEntity.GeometryRevision = 0;
};

// Static world-space OBBs are map assets, shared by every observation client.
::PBench.MapEntity.GetGeometry <- function(ent, policy) {
    local index = ent.entindex();
    local asset = index in ::PBench.MapEntity.Geometry ? ::PBench.MapEntity.Geometry[index] : null;
    if (asset != null && asset.ent == ent && asset.policy == policy
        && policy == "static" && asset.corners.len() == 8) return asset;
    local corners = ::PBench.Entity.GetWorldBoundingBoxCorners(ent);
    ::PBench.MapEntity.GeometryRevision += 1;
    asset = { ent = ent, policy = policy, corners = corners,
        revision = ::PBench.MapEntity.GeometryRevision };
    ::PBench.MapEntity.Geometry.rawset(index, asset);
    return asset;
};

::PBench.MapEntity.GetClass <- function(targetname) {
    if (targetname == null || targetname == "") {
        return "";
    }
    if (targetname in ::PBench.MapEntity.Classes) {
        return ::PBench.MapEntity.Classes[targetname];
    }
    return "";
};

::PBench.MapEntity.GetCategory <- function(targetname) {
    if (targetname == null || targetname == "") {
        return "";
    }
    if (targetname in ::PBench.MapEntity.Categories) {
        return ::PBench.MapEntity.Categories[targetname];
    }
    return "";
};

::PBench.MapEntity.GetPredicateRoot <- function(targetname) {
    // "progress" is a reserved pseudo-target for milestone state
    // ((progress, IsDone, id)), not a map entity.
    if (targetname == "progress") {
        return "Progress";
    }
    local classname = ::PBench.MapEntity.GetClass(targetname);
    if (classname == ""
        || !("Device" in ::PBench)
        || !("GetPredicateRootForClass" in ::PBench.Device)) {
        return "";
    }
    return ::PBench.Device.GetPredicateRootForClass(classname);
};

::PBench.MapEntity.Register <- function(targetname, classname, category = "", entityIndex = null) {
    if (targetname == null || targetname == "") {
        return false;
    }

    local record = ::PBench.MapEntity.GetRecord(targetname);
    if (record != null) {
        if ((classname != "" && record.classname != "" && classname != record.classname)
            || (entityIndex != null && record.entity_index != null && entityIndex != record.entity_index)) {
            ::PBench.MapEntity.RegistrationError = "conflicting map entity registration: " + targetname;
            throw ::PBench.MapEntity.RegistrationError;
        }
        if (classname == "") classname = record.classname;
        if (category == "") category = record.category;
        if (entityIndex == null) entityIndex = record.entity_index;
        if (record.classname != classname || record.entity_index != entityIndex) {
            record.ent = null;
            record.next_resolve_at = 0.0;
        }
        record.classname = classname;
        record.category = category;
        record.entity_index = entityIndex;
    }
    else {
        record = {
            targetname = targetname,
            classname = classname,
            category = category,
            entity_index = entityIndex,
            ent = null,
            next_resolve_at = 0.0,
            resolve_status = "not_attempted",
            resolve_error = "",
            resolve_attempts = 0,
            candidate_count = 0
        };
        ::PBench.MapEntity.Records.rawset(targetname, record);
    }
    // An entity may also register trigger outputs; category is not its kind.
    record.rawset("kind", (classname == "pbench_plane" || classname == "pbench_volume")
        ? "geometry" : "entity");
    ::PBench.MapEntity.Classes.rawset(targetname, classname);
    ::PBench.MapEntity.Categories.rawset(targetname, category);

    local root = ::PBench.MapEntity.GetPredicateRoot(targetname);
    if (root == "" || !(root in ::PBench)) {
        return true;
    }

    local owner = ::PBench[root];
    if ("EnsureEntityState" in owner) {
        owner.EnsureEntityState(targetname, classname, category);
    }
    return true;
};

::PBench.MapEntity.GetRecord <- function(targetname) {
    return targetname in ::PBench.MapEntity.Records
        ? ::PBench.MapEntity.Records[targetname] : null;
};

::PBench.MapEntity.IsValidHandle <- function(ent) {
    if (ent == null) return false;
    try { return ent.IsValid(); }
    catch (e) { return false; }
};

// Preserve Seen's name -> configured index -> unique classname resolution.
::PBench.MapEntity.ResolveRecord <- function(record) {
    record.resolve_attempts += 1;
    record.resolve_status = "not_found";
    record.resolve_error = "";
    record.candidate_count = 0;
    local ent = null;
    try {
        while ((ent = ::Entities.FindByName(ent, record.targetname)) != null) {
            if (record.classname == "" || ent.GetClassname() == record.classname) {
                record.resolve_status = "targetname";
                return ent;
            }
        }
    }
    catch (e) { record.resolve_error = "FindByName: " + e; }
    if (record.classname == "") return null;
    local onlyCandidate = null;
    ent = null;
    try {
        while ((ent = ::Entities.FindByClassname(ent, record.classname)) != null) {
            record.candidate_count += 1;
            onlyCandidate = ent;
            if (record.entity_index != null && ent.entindex() == record.entity_index) {
                record.resolve_status = "entity_index";
                return ent;
            }
        }
    }
    catch (e) {
        record.resolve_error = "FindByClassname: " + e;
        record.resolve_status = "error";
        return null;
    }
    if (record.candidate_count == 1) {
        record.resolve_status = "unique_classname";
        return onlyCandidate;
    }
    if (record.candidate_count > 1) record.resolve_status = "ambiguous_classname";
    return null;
};

::PBench.MapEntity.Resolve <- function(targetname, force = false) {
    local record = ::PBench.MapEntity.GetRecord(targetname);
    if (record == null) return null;
    if (record.kind == "geometry") {
        record.resolve_status = "geometry";
        return null;
    }
    if (::PBench.MapEntity.IsValidHandle(record.ent)) return record.ent;
    record.ent = null;
    local now = Time();
    if (!force && now < record.next_resolve_at) return null;
    record.next_resolve_at = now + ::PBench.MapEntity.ResolveRetryInterval;
    record.ent = ::PBench.MapEntity.ResolveRecord(record);
    return record.ent;
};

::PBench.MapEntity.BindAll <- function() {
    if (::PBench.MapEntity.RegistrationError != "") throw ::PBench.MapEntity.RegistrationError;
    local unresolved = 0;
    foreach (targetname, record in ::PBench.MapEntity.Records) {
        if (record.kind == "geometry") {
            record.resolve_status = "geometry";
            continue;
        }
        if (::PBench.MapEntity.Resolve(targetname, true) == null) unresolved += 1;
    }
    return unresolved == 0;
};

printl("PBench map_entity loaded.");
printl("********** PBench MapEntity **********");
