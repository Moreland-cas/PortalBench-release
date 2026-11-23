// Run in Portal 2 after loading core, source_entity, visibility, and seen.
// All replaced functions are restored, including when an assertion fails.
local check = function(ok, message) { if (!ok) throw message; };
local near = function(a, b) { return (a-b).Length() < 0.001; };
local make = function(name, classname, origin, angles, low, high) {
    return {
        GetName = function():(name) { return name; },
        GetClassname = function():(classname) { return classname; },
        GetOrigin = function():(origin) { return origin; },
        GetAngles = function():(angles) { return angles; },
        GetBoundingMins = function():(low) { return low; },
        GetBoundingMaxs = function():(high) { return high; },
        GetModelName = function() { return ""; }
    };
};
local savedEntities = ::Entities;
local savedResolve = ::PBench.Seen.ResolveEntity;
local savedVisible = ::PBench.SurfaceVisibility.IsVisible;
local savedPortal = ::PBench.Entity.IsPointVisibleThroughPortalWithContext;
local savedSamples = ::PBench.Entity.GetVisibilitySamplePoints;
local savedAllow = ::PBench.Seen.AllowPortalVisibility;
local failure = null;
local stats = {groups=0, corrections=0, direct=0, portal=0, ordinary=0};
try {
    foreach (classname in ["trigger_portal_cleanser", "trigger_hurt"]) {
        local first = make("barrier", classname, Vector(100,0,0), Vector(0,90,0),
            Vector(-1,-4,-2), Vector(1,4,2));
        local second = make("barrier", classname, Vector(100,20,0), Vector(0,90,0),
            Vector(-1,-4,-2), Vector(1,4,2));
        // Wrong names and wrong classes must never enlarge the merged box.
        local otherClass = make("barrier", "prop_dynamic", Vector(900,900,900),
            Vector(0,0,0), Vector(-1,-1,-1), Vector(1,1,1));
        local otherName = make("barrier_extra", classname, Vector(800,800,800),
            Vector(0,0,0), Vector(-1,-1,-1), Vector(1,1,1));
        local members = [first, second, otherClass, otherName];
        ::Entities = {FindByName = function(previous, name):(members) {
            if (previous == null) return members[0];
            for (local i=0; i<members.len()-1; i+=1)
                if (members[i] == previous) return members[i+1];
            return null;
        }};
        local corners = ::PBench.Seen.GetBoundingBoxCorners(first);
        check(corners.len()==8, "merged box needs eight corners");
        check(near(corners[0], Vector(96,-1,-2)), "rotated merged minimum wrong");
        check(near(corners[7], Vector(104,21,2)), "rotated merged maximum wrong");
        local fromSecond = ::PBench.Seen.GetBoundingBoxCorners(second);
        for (local i=0; i<8; i+=1)
            check(near(corners[i], fromSecond[i]), "group depends on resolved member");
        stats.groups += 1;

        ::PBench.Seen.ResolveEntity = function(spec):(first) { return first; };
        ::PBench.SurfaceVisibility.IsVisible = function(faces, context):(check, near, stats) {
            check(faces.len()==6, "merged box faces missing");
            local high=false;
            foreach (face in faces) foreach (point in face)
                if (near(point, Vector(104,21,2))) high=true;
            check(high, "SpecVisibility used the single-member box");
            stats.direct += 1;
            return true;
        };
        ::PBench.Seen.AllowPortalVisibility = false;
        local result = ::PBench.Seen.SpecVisibility({}, {}, {});
        check(result.visible && result.error=="", "direct visibility failed: " + result.error);

        ::PBench.SurfaceVisibility.IsVisible = function(faces, context) { return false; };
        ::PBench.Entity.IsPointVisibleThroughPortalWithContext = function(point, context, portal):(near, stats) {
            stats.portal += 1;
            return near(point, Vector(104,21,2));
        };
        ::PBench.Seen.AllowPortalVisibility = true;
        result = ::PBench.Seen.SpecVisibility({}, {}, {});
        check(result.visible && result.error=="", "portal fallback missed merged corners: " + result.error);

        // An unnamed hazard must not group all unnamed brushes together.
        local unnamed = make("", classname, Vector(0,0,0), Vector(0,90,0),
            Vector(-1,-4,-2), Vector(1,4,2));
        local expected = ::PBench.Entity.GetWorldBoundingBoxCorners(unnamed);
        local actual = ::PBench.Seen.GetBoundingBoxCorners(unnamed);
        for (local i=0; i<8; i+=1) check(near(expected[i], actual[i]), "unnamed geometry changed");
        members.resize(1);
        expected = ::PBench.Entity.GetWorldBoundingBoxCorners(first);
        actual = ::PBench.Seen.GetBoundingBoxCorners(first);
        for (local i=0; i<8; i+=1) check(near(expected[i], actual[i]), "singleton OBB changed");
    }

    local button = make("button", "prop_floor_button", Vector(0,0,0), Vector(0,0,0),
        Vector(-10,-10,-100), Vector(10,10,100));
    local corrected = ::PBench.Seen.GetBoundingBoxCorners(button);
    check(fabs(corrected[0].z-(-6.250002))<0.001, "lower bbox correction lost");
    check(fabs(corrected[7].z-17.3133)<0.001, "upper bbox correction lost");
    stats.corrections += 1;
    ::PBench.Seen.ResolveEntity = function(spec):(button) { return button; };
    ::PBench.Entity.GetVisibilitySamplePoints = function(ent) { return [Vector(777,0,0)]; };
    ::PBench.Entity.IsPointVisibleThroughPortalWithContext = function(point, context, portal):(near, stats) {
        stats.ordinary += 1;
        return near(point, Vector(777,0,0));
    };
    local result = ::PBench.Seen.SpecVisibility({}, {}, {});
    check(result.visible && result.error=="", "ordinary portal samples changed");
}
catch(e) { failure=e; }
::Entities = savedEntities;
::PBench.Seen.ResolveEntity = savedResolve;
::PBench.SurfaceVisibility.IsVisible = savedVisible;
::PBench.Entity.IsPointVisibleThroughPortalWithContext = savedPortal;
::PBench.Entity.GetVisibilitySamplePoints = savedSamples;
::PBench.Seen.AllowPortalVisibility = savedAllow;
if (failure != null) throw failure;
printl("__SEEN_MERGE_TESTS_PASSED__ groups=" + stats.groups
    + " corrections=" + stats.corrections + " direct=" + stats.direct
    + " portal_samples=" + stats.portal + " ordinary=" + stats.ordinary);
