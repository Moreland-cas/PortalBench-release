// One bounded observation transaction. Geometry stays in the map registry;
// this module owns only the current camera/candidate snapshot and ray queries.
IncludeScript("pbench/map/barrier");
::PBench.Segmentation <- {};
::PBench.Segmentation.Snapshot <- null;
::PBench.Segmentation.IdentityHandles <- {};
::PBench.Segmentation.IdentitySequence <- 0;
::PBench.Segmentation.IdentityEpoch <- null;

::PBench.Segmentation.EntityIdentity <- function(ent) {
    local index = ent.entindex();
    local handles = ::PBench.Segmentation.IdentityHandles;
    if (!(index in handles) || handles[index].ent != ent) {
        ::PBench.Segmentation.IdentitySequence += 1;
        handles.rawset(index, { ent = ent, serial = ::PBench.Segmentation.IdentitySequence });
    }
    return "entity:" + handles[index].serial;
};

::PBench.Segmentation.InstanceUid <- function(ent, sceneEpoch = null, generation = null) {
    if (!::PBench.Segmentation.Valid(ent)
        || ::PBench.Segmentation.IdentityEpoch == null) return "";
    if (sceneEpoch == null) {
        sceneEpoch = ("MapEntity" in ::PBench && ::PBench.MapEntity.Epoch != null)
            ? ::PBench.MapEntity.Epoch : ::PBench.Segmentation.IdentityEpoch;
    }
    if (generation == null) {
        generation = "MapEntity" in ::PBench ? ::PBench.MapEntity.Generation : 0;
    }
    return ::PBench.Segmentation.IdentityEpoch + ":" + sceneEpoch + ":"
        + generation + ":" + ::PBench.Segmentation.EntityIdentity(ent);
};
// Wire IDs are checked against Python's supported-class table by the tests.
::PBench.Segmentation.Classes <- [
    "prop_weighted_cube", "prop_monster_box", "npc_portal_turret_floor",
    "prop_floor_button", "prop_floor_cube_button", "prop_floor_ball_button",
    "prop_button", "prop_laser_catcher", "prop_laser_relay", "trigger_portal_cleanser",
    "prop_testchamber_door", "prop_portal", "projected_wall_entity",
    "trigger_tractorbeam", "player", "pbench_plane", "pbench_volume",
    "trigger_hurt", "env_portal_laser", "prop_wall_projector", "prop_tractor_beam",
    "trigger_catapult", "func_clip_vphysics", "prop_dynamic", "func_brush",
    "func_door_rotating", "func_movelinear", "func_door", "barrier"
];
// Per-classname collection rules: the one home for every special case that
// used to live in Add/Begin if-branches. volatile classes re-enter every
// sweep and never ride the registry path; prefix filters drop engine
// helpers that merely share a classname; shape_rename rewrites matching
// func_clip_vphysics slabs to the wire alias; sweep classes collect from
// another engine classname, and scene_rects replaces the per-pane sweep
// with the cached merged rectangles in scene mode. Every ClipShapeProfiles
// name must carry a sweep rule here. The geometry_policy on snapshot items
// (static/moving/volatile) is a different, per-item concept.
::PBench.Segmentation.ClassRules <- {
    prop_weighted_cube =      { volatile = true },
    prop_monster_box =        { volatile = true },
    npc_portal_turret_floor = { volatile = true },
    projected_wall_entity =   { volatile = true },
    trigger_hurt =            { volatile = true, prefix = "barrierhazard" },
    trigger_portal_cleanser = { volatile = true, prefix = "barrierhazard" },
    trigger_tractorbeam =     { volatile = true },
    prop_portal =             { volatile = true, enumerate = "portals" },
    func_door =               { volatile = true, prefix = "stairs" },
    func_clip_vphysics =      { shape_rename = true },
    barrier =                 { sweep = "func_clip_vphysics", scene_rects = true }
};

::PBench.Segmentation.RulesFor <- function(classname) {
    local rules = ::PBench.Segmentation.ClassRules;
    return (classname in rules) ? rules[classname] : null;
};

::PBench.Segmentation.IsVolatileClass <- function(classname) {
    local rules = ::PBench.Segmentation.RulesFor(classname);
    return rules != null && ("volatile" in rules);
};

::PBench.Segmentation.Contains <- function(values, wanted) {
    foreach (value in values) if (value == wanted) return true;
    return false;
};

// Spec active_when gates hide deactivated fizzlers, laser fields, and
// gel-dependent planes from snapshots; every failure mode stays visible.
::PBench.Segmentation.GateOpen <- function(targetname) {
    if ("Gating" in ::PBench && "IsActive" in ::PBench.Gating) {
        return ::PBench.Gating.IsActive(targetname);
    }
    return true;
};

::PBench.Segmentation.Valid <- function(ent) {
    try { return ent != null && ent.IsValid(); }
    catch (e) { return false; }
};

::PBench.Segmentation.Check <- function(token) {
    local snap = ::PBench.Segmentation.Snapshot;
    if (snap == null || snap.token != token) throw "segmentation snapshot expired";
    if (snap.scene && (snap.generation != ::PBench.MapEntity.Generation
        || snap.epoch != ::PBench.MapEntity.Epoch)) throw "scene registry changed during segmentation";
    if (!::PBench.Segmentation.Valid(snap.player)) throw "segmentation player changed";
    if (Time() < snap.time) throw "game time reset during segmentation";
    return snap;
};

::PBench.Segmentation.PrintItem <- function(json) {
    printl(::PBench.ApiControl.InstanceBBoxBatchInstance + json);
};

::PBench.Segmentation.Error <- function(e) {
    printl(::PBench.ApiControl.InstanceBBoxBatchError + "{\"error\":" + ::PBench.Json.String("" + e) + "}");
};

::PBench.Segmentation.Add <- function(snap, ent, policy) {
    if (!::PBench.Segmentation.Valid(ent)) return;
    local classname = ent.GetClassname();
    local targetname = ::PBench.Entity.GetName(ent);
    // Prefix filters (ClassRules): hazard triggers are the puzzle-maker's
    // barrier hazards only -- goo and lift helpers stay invisible -- and
    // stairs are the func_door brushes named stairs*, which carry no
    // map-spec entry, so unrelated func_doors are dropped here.
    local rules = ::PBench.Segmentation.RulesFor(classname);
    if (rules != null && "prefix" in rules && targetname.find(rules.prefix) != 0) return;
    if (!::PBench.Segmentation.GateOpen(targetname)) return;
    local index = ent.entindex();
    if (index in snap.by_index) return;
    // Glass and grate panes are func_clip_vphysics slabs with empty
    // targetnames; a sorted-extent shape match renames them on the wire so
    // Python maps them from the classname alone, while unmatched clips stay
    // func_clip_vphysics (gel_dropper) on their annotated records path.
    if (rules != null && "shape_rename" in rules) {
        local shape = ::PBench.Entity.MatchClipShape(ent);
        if (shape != null) classname = shape;
    }
    local item = { ent = ent, index = index, policy = policy, corners = null,
        classname = classname, targetname = targetname, synthetic = false,
        identity = ::PBench.Segmentation.EntityIdentity(ent) };
    snap.items.append(item);
    snap.by_index.rawset(index, item);
};

::PBench.Segmentation.AddPlane <- function(snap, targetname, plane) {
    if (plane == null || !("corner" in plane) || !("u" in plane)
        || !("v" in plane) || !("normal" in plane) || !("thickness" in plane)) return;
    if (!::PBench.Segmentation.GateOpen(targetname)) return;
    // Source entity indexes are bounded by the engine's entity table. These
    // IDs exist only inside this snapshot and are never exposed as entities.
    local index = 1000000 + snap.synthetic_count;
    snap.synthetic_count += 1;
    local halfNormal = plane.normal * (plane.thickness * 0.5);
    local opposite = plane.corner + plane.u + plane.v;
    local corners = [
        plane.corner - halfNormal, plane.corner + halfNormal,
        plane.u_corner - halfNormal, plane.u_corner + halfNormal,
        plane.v_corner - halfNormal, plane.v_corner + halfNormal,
        opposite - halfNormal, opposite + halfNormal
    ];
    local item = { ent = null, index = index, policy = "static", corners = corners,
        classname = "pbench_plane", targetname = targetname, synthetic = true,
        identity = "plane:" + targetname };
    snap.items.append(item);
    snap.by_index.rawset(index, item);
};

::PBench.Segmentation.AddVolume <- function(snap, targetname, volume) {
    if (volume == null || !("corner" in volume) || !("a" in volume)
        || !("b" in volume) || !("c" in volume)) return;
    if (!::PBench.Segmentation.GateOpen(targetname)) return;
    // Same synthetic contract as planes: the index exists only inside this
    // snapshot and is never exposed as a real entity.
    local index = 1000000 + snap.synthetic_count;
    snap.synthetic_count += 1;
    local corner = volume.corner;
    local a = volume.a, b = volume.b, c = volume.c;
    local corners = [
        corner, corner + a, corner + b, corner + a + b,
        corner + c, corner + a + c, corner + b + c, corner + a + b + c
    ];
    local item = { ent = null, index = index, policy = "static", corners = corners,
        classname = "pbench_volume", targetname = targetname, synthetic = true,
        identity = "volume:" + targetname };
    snap.items.append(item);
    snap.by_index.rawset(index, item);
};

::PBench.Segmentation.AddBarrierRect <- function(snap, rect) {
    // Same synthetic contract as planes and volumes: the index exists only
    // inside this snapshot and never resolves to a real Source entity.
    local index = 1000000 + snap.synthetic_count;
    snap.synthetic_count += 1;
    local item = { ent = null, index = index, policy = "static", corners = rect.corners,
        classname = "barrier", targetname = rect.name, synthetic = true,
        identity = "barrier:" + rect.name };
    snap.items.append(item);
    snap.by_index.rawset(index, item);
};

::PBench.Segmentation.Begin <- function(scene, classIds, token, includeVolumes = false, includeLayout = false) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        ::PBench.Segmentation.Snapshot = null;
        if (::PBench.Segmentation.IdentityEpoch == null) ::PBench.Segmentation.IdentityEpoch = token;
        if (scene) {
            ::PBench.ApiControl.RequireSceneRegistry();
            if (!("GetGeometry" in ::PBench.MapEntity))
                throw "scene geometry cache unavailable; update map/entity_registry and run init_pbench";
        }
        local classnames = [];
        foreach (id in classIds) classnames.append(::PBench.Segmentation.Classes[id]);
        local player = ::PBench.Player.Get();
        local eye = ::PBench.PlayerView.GetEyePosition(player);
        local basis = ::PBench.PlayerView.GetBasis(player);
        if (player == null || eye == null || basis == null) throw "player view unavailable";
        local snap = { token = token, scene = scene, player = player, eye = eye, basis = basis,
            time = Time(), epoch = token, generation = 0, items = [], by_index = {}, synthetic_count = 0 };
        if (scene) {
            if (::PBench.MapEntity.Epoch == null) ::PBench.MapEntity.Epoch = token;
            snap.epoch = ::PBench.MapEntity.Epoch;
            snap.generation = ::PBench.MapEntity.Generation;
            local stale = [];
            foreach (index, asset in ::PBench.MapEntity.Geometry) {
                if (!::PBench.Segmentation.Valid(asset.ent)) stale.append(index);
            }
            foreach (index in stale) ::PBench.MapEntity.Geometry.rawdelete(index);
            foreach (name, record in ::PBench.MapEntity.Records) {
                if (record.kind == "geometry" || !::PBench.Segmentation.Contains(classnames, record.classname)
                    || ::PBench.Segmentation.IsVolatileClass(record.classname)) continue;
                local policy = "geometry_policy" in record ? record.geometry_policy
                    : "moving";
                ::PBench.Segmentation.Add(snap, ::PBench.MapEntity.Resolve(name, true), policy);
            }
            if (::PBench.Segmentation.Contains(classnames, "pbench_plane")
                && "Plane" in ::PBench && "Items" in ::PBench.Plane) {
                foreach (name, plane in ::PBench.Plane.Items)
                    ::PBench.Segmentation.AddPlane(snap, name, plane);
            }
            // Volumes are requested whole, never per subgoal: the caller
            // decides whether milestone regions are public knowledge.
            if (includeVolumes && "Volume" in ::PBench && "Items" in ::PBench.Volume) {
                foreach (name, volume in ::PBench.Volume.Items)
                    ::PBench.Segmentation.AddVolume(snap, name, volume);
            }
        }
        foreach (classname in classnames) {
            local rules = ::PBench.Segmentation.RulesFor(classname);
            // Shape-alias classes (ClassRules sweep) carry no map-spec entry,
            // so their collection bypasses the scene deferral below. Scene
            // mode emits the cached merged rectangles instead of per-pane
            // boxes; other modes keep the per-pane sweep.
            if (rules != null && "sweep" in rules) {
                if (scene && "scene_rects" in rules) {
                    foreach (rect in ::PBench.Barrier.EnsureRects())
                        ::PBench.Segmentation.AddBarrierRect(snap, rect);
                    continue;
                }
                local clip = null;
                while ((clip = Entities.FindByClassname(clip, rules.sweep)) != null) {
                    if (::PBench.Entity.MatchClipShape(clip) != null)
                        ::PBench.Segmentation.Add(snap, clip, "volatile");
                }
                continue;
            }
            // Scene mode defers static classes to the registry path above.
            if (scene && !::PBench.Segmentation.IsVolatileClass(classname)) continue;
            if (rules != null && "enumerate" in rules
                && "Portal" in ::PBench && "GetObservationEntities" in ::PBench.Portal) {
                foreach (ent in ::PBench.Portal.GetObservationEntities())
                    ::PBench.Segmentation.Add(snap, ent, "volatile");
                continue;
            }
            local ent = null;
            while ((ent = Entities.FindByClassname(ent, classname)) != null)
                ::PBench.Segmentation.Add(snap, ent, "volatile");
        }
        // World-portal twins share names. The registry binds only one handle;
        // collect every physical instance so the elevator-side door is visible.
        if (scene && ::PBench.Segmentation.Contains(classnames, "prop_testchamber_door")) {
            local door = null;
            while ((door = Entities.FindByClassname(door, "prop_testchamber_door")) != null) {
                local name = ::PBench.Entity.GetName(door);
                local record = ::PBench.MapEntity.GetRecord(name);
                if (name == "@entrance_airlock_door"
                    || (record != null && record.classname == "prop_testchamber_door")) {
                    ::PBench.Segmentation.Add(snap, door, "static");
                }
            }
        }
        // Share Seen's latched gate; keep the entrance subject to normal
        // visibility tests. Before the gate opens the snapshot collapses to
        // the entrance door -- unless the caller also wants the whole-scene
        // layout, in which case every other member is only marked
        // gate_hidden: the projected-object pipeline (objects, traces,
        // identity registry) treats hidden members as absent exactly as
        // before, while the layout, already active_when-gated, still
        // publishes their boxes.
        if (scene && !::PBench.Seen.IsGateOpen()) {
            local entrance = ::PBench.MapEntity.Resolve(::PBench.Seen.Gate.door);
            local retained = [];
            foreach (item in snap.items) {
                local entryDoor = !item.synthetic && (item.ent == entrance
                    || (item.classname == "prop_testchamber_door"
                        && item.targetname == "@entrance_airlock_door"));
                if (includeLayout) {
                    if (!entryDoor) item.gate_hidden <- true;
                }
                else if (entryDoor) retained.append(item);
            }
            if (!includeLayout) {
                snap.items = retained;
                snap.by_index.clear();
                foreach (item in retained) snap.by_index.rawset(item.index, item);
            }
        }
        ::PBench.Segmentation.Snapshot = snap;
        local json = "{\"snapshot_id\":" + ::PBench.Json.String(token)
            + ",\"epoch\":" + ::PBench.Json.String(snap.epoch)
            + ",\"generation\":" + snap.generation + ",\"count\":" + snap.items.len()
            + ",\"time\":" + snap.time + ",\"eye\":" + ::PBench.Json.Vector(eye)
            + ",\"forward\":" + ::PBench.Json.Vector(basis.forward)
            + ",\"right\":" + ::PBench.Json.Vector(basis.right)
            + ",\"up\":" + ::PBench.Json.Vector(basis.up)
            + ",\"player_velocity\":" + ::PBench.Json.Vector(player.GetVelocity())
            + ",\"fov\":" + ::PBench.Entity.actual_hfov + "}";
        ::PBench.Segmentation.PrintItem(json);
    }
    catch (e) { ::PBench.Segmentation.Error(e); }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.Segmentation.Read <- function(token, start, count, knownRevision) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        local snap = ::PBench.Segmentation.Check(token);
        // All portal consumers share the last VScript-owned detector batch.
        // Unknown link state omits the field and yields generic portal classes.
        local portalPairActive = null;
        if ("Portal" in ::PBench && "IsPairActive" in ::PBench.Portal) {
            portalPairActive = ::PBench.Portal.IsPairActive();
        }
        for (local i = start; i < snap.items.len() && i < start + count; i += 1) {
            local item = snap.items[i];
            if (!item.synthetic && !::PBench.Segmentation.Valid(item.ent))
                throw "entity changed during segmentation";
            // Engine-invalidated portal remnants (truth "ghost"/"absent")
            // are flagged for the client to drop: the engine no longer
            // renders them, so they must not reach agent-facing payload.
            local portalGhost = false;
            local portalPresenceKnown = true;
            if (item.classname == "prop_portal" && !item.synthetic
                && "Portal" in ::PBench && "IsRealPortal" in ::PBench.Portal
                && "ColorNameForEntity" in ::PBench.Portal) {
                local portalColorName = ::PBench.Portal.ColorNameForEntity(
                    item.ent, item.index);
                if (portalColorName != null) {
                    local presence = ::PBench.Portal.IsRealPortal(portalColorName);
                    portalGhost = presence == false;
                    portalPresenceKnown = presence != null;
                }
            }
            local revision = item.synthetic ? 1 : 0;
            if (snap.scene && !item.synthetic) {
                local asset = ::PBench.MapEntity.GetGeometry(item.ent, item.policy);
                item.corners = asset.corners;
                revision = asset.revision;
            }
            else if (!item.synthetic) item.corners = ::PBench.Entity.GetWorldBoundingBoxCorners(item.ent);
            local json = "{\"entity_index\":" + item.index
                + ",\"instance_uid\":" + ::PBench.Json.String(item.synthetic
                    ? ::PBench.Segmentation.IdentityEpoch + ":" + snap.epoch + ":"
                        + snap.generation + ":" + item.identity
                    : ::PBench.Segmentation.InstanceUid(item.ent, snap.epoch, snap.generation))
                + ",\"targetname\":" + ::PBench.Json.String(item.targetname)
                + ",\"classname\":" + ::PBench.Json.String(item.classname)
                // The model path is the only discriminator between cube
                // variants sharing the prop_weighted_cube classname.
                + ",\"model\":" + ::PBench.Json.String(item.synthetic
                    ? "" : ::PBench.Entity.GetModelName(item.ent))
                // The live pair state is the discriminator between the
                // active_*_portal and inactive_*_portal semantic classes;
                // the model path alone carries the color.
                + (item.classname == "prop_portal" && !item.synthetic
                    && portalPairActive != null
                    && portalPresenceKnown
                    ? ",\"portal_pair_active\":"
                        + (portalPairActive ? "true" : "false")
                    : "")
                + (portalGhost ? ",\"portal_ghost\":true" : "")
                + ",\"synthetic\":" + (item.synthetic ? "true" : "false")
                + (item.rawin("gate_hidden") ? ",\"gate_hidden\":true" : "")
                + ",\"policy\":" + ::PBench.Json.String(item.policy)
                + ",\"revision\":" + revision;
            // Invalid geometry is explicit, so a client never reuses an old OBB.
            if (item.corners.len() != 8 || item.policy != "static" || revision > knownRevision) {
                json += ",\"corners\":[";
                for (local j = 0; j < item.corners.len(); j += 1) {
                    if (j > 0) json += ",";
                    json += ::PBench.Json.Vector(item.corners[j]);
                }
                json += "]";
            }
            ::PBench.Segmentation.PrintItem(json + "}");
        }
    }
    catch (e) { ::PBench.Segmentation.Error(e); }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.Segmentation.Trace <- function(token, requests) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        local snap = ::PBench.Segmentation.Check(token);
        // A snapshot can span several console commands while the game runs.
        // Share bounds within this batch, then refresh on the next Trace call.
        local traceContext = ::PBench.Entity.CreateTraceContext();
        foreach (request in requests) {
            local index = request[0];
            local points = request[1];
            if (!(index in snap.by_index) || typeof points != "array"
                || points.len() < 1 || points.len() > 8) throw "invalid trace request; update segmentation scripts";
            local item = snap.by_index[index];
            if ((!item.synthetic && !::PBench.Segmentation.Valid(item.ent)) || item.corners == null
                || item.corners.len() != 8) throw "entity changed during segmentation";
            local visible = 0;
            for (local i = 0; i < points.len(); i += 1) {
                local xyz = points[i];
                if (typeof xyz != "array" || xyz.len() != 3) throw "invalid trace point";
                local point = Vector(xyz[0], xyz[1], xyz[2]);
                if (::PBench.ApiControl.IsCachedFrustumPointUnoccluded(
                    point, snap.eye, snap.player, 8.0, traceContext)) {
                    visible = visible | (1 << i);
                    // One clear surface sample is sufficient; remaining rays are skipped.
                    break;
                }
            }
            ::PBench.Segmentation.PrintItem("{\"entity_index\":" + index + ",\"visible_mask\":" + visible + "}");
        }
    }
    catch (e) { ::PBench.Segmentation.Error(e); }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};

::PBench.Segmentation.Finish <- function(token) {
    printl(::PBench.ApiControl.InstanceBBoxBatchBegin);
    try {
        ::PBench.Segmentation.Check(token);
        ::PBench.Segmentation.Snapshot = null;
    }
    catch (e) { ::PBench.Segmentation.Error(e); }
    printl(::PBench.ApiControl.InstanceBBoxBatchEnd);
};
