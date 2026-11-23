// Run through test_vscript_query_efficiency.py: all modules and engine adapters
// below live in a disposable namespace, with no changes to the active map.
local summary = {checks=0};
local check = function(ok, message):(summary) {
    if (!ok) throw message;
    summary.checks+=1;
};
local t = { angleReads=0, controllerReads=0, angles=Vector(10,20,0),
    badEyes=false, badController=false, playerIndex=42, playerAvailable=true,
    scans=0, boundsReads=0, clips=[], wall=false, crossCalls=0 };
local player = {
    entindex=function():(t) { return t.playerIndex; },
    IsValid=function() { return true; },
    GetOrigin=function() { return Vector(5,5,5); },
    GetAngles=function() { return Vector(0,0,0); },
    EyePosition=function() { return Vector(5,5,64); },
    GetVelocity=function() { return Vector(3,4,0); }
};
local eyes = {
    GetAngles=function():(t) {
        t.angleReads+=1;
        if (t.badEyes) throw "deleted eyes";
        return t.angles;
    },
    GetForwardVector=function() { return Vector(1,0,0); },
    GetLeftVector=function() { return Vector(0,-1,0); },
    GetUpVector=function() { return Vector(0,0,1); }
};
local controller = {GetName=function():(t) {
    t.controllerReads+=1;
    if (t.badController) throw "deleted controller";
    return "fake tracker";
}};
::PBench.Player.Get <- function():(t,player) { return t.playerAvailable ? player : null; };
local state = { player=player, controller=controller, eyes=eyes };
::PBench.PlayerView.State = state;
local view = ::PBench.PlayerView.GetSnapshot(player);
check(view != null && view.angles == t.angles && view.eyes == eyes, "snapshot fields");
check(t.angleReads==1 && t.controllerReads==1, "snapshot must read angles/controller once");
foreach (query in [::PBench.PlayerView.IsReady, ::PBench.PlayerView.GetEyes,
                   ::PBench.PlayerView.GetBasis, ::PBench.PlayerView.StatusJson,
                   ::PBench.ApiControl.PoseJson, ::PBench.Effort.ReadSample]) {
    t.angleReads=0; t.controllerReads=0;
    local result = query();
    check(result != null && t.angleReads==1 && t.controllerReads==1,
          "each view/pose/effort query must read one fresh snapshot");
}
local sample = ::PBench.Effort.ReadSample();
check(sample.angles.y==20 && sample.speed==5, "effort sample values");
printl("__OPTIMIZED_POSE__"+::PBench.ApiControl.PoseJson());
t.angles=Vector(0,0,370);
check(::PBench.PlayerView.IsValid(player), "sentinel tracker is valid");
check(!::PBench.PlayerView.IsReady(player), "sentinel tracker is not ready");
check(::PBench.PlayerView.GetEyes(player)==null, "sentinel eyes unavailable");
check(::PBench.PlayerView.Ensure(player)==state, "Ensure must reuse initializing tracker");
t.angles=null;
check(::PBench.PlayerView.IsValid(player) && !::PBench.PlayerView.IsReady(player),
      "null angles must remain valid but unready");
t.angles=Vector(30,40,0);
check(::PBench.PlayerView.GetSnapshot(player).angles.y==40, "next read must see fresh angles");
t.badController=true; t.angleReads=0;
check(::PBench.PlayerView.GetSnapshot(player)==null && t.angleReads==0, "deleted controller");
t.badController=false; t.badEyes=true;
check(::PBench.PlayerView.GetSnapshot(player)==null, "deleted eyes");
t.badEyes=false; t.playerIndex=-1;
check(::PBench.PlayerView.GetSnapshot(player)==null, "invalid player index");
t.playerIndex=42;
check(::PBench.PlayerView.GetSnapshot({entindex=function(){return 43;}})==null, "different player");
::PBench.PlayerView.State=null;
check(::PBench.PlayerView.GetSnapshot(player)==null, "missing tracker");
::PBench.PlayerView.State=state; t.playerAvailable=false;
check(::PBench.PlayerView.GetSnapshot()==null, "missing player");
t.playerAvailable=true;

// A deterministic adapter exposes scans, bbox reads and moving/deleted clips.
::PBench.TestEntities.FindByClassname <- function(previous, classname):(t) {
    if (previous==null) t.scans+=1;
    for (local i=0; i<t.clips.len(); i+=1) {
        if (previous==null) return t.clips[0];
        if (t.clips[i]==previous && i+1<t.clips.len()) return t.clips[i+1];
    }
    return null;
};
local oldMins=::PBench.Entity.GetAbsBBoxMins, oldMaxs=::PBench.Entity.GetAbsBBoxMaxs;
::PBench.Entity.GetAbsBBoxMins=function(ent):(t) {t.boundsReads+=1; return ent.mins;};
::PBench.Entity.GetAbsBBoxMaxs=function(ent):(t) {t.boundsReads+=1; return ent.maxs;};
local clip = {mins=Vector(20,-5,-5),maxs=Vector(30,5,5),alive=true,
    IsValid=function(){return this.alive;}};
local clip2 = {mins=Vector(50,-5,-5),maxs=Vector(60,5,5),alive=true,
    IsValid=function(){return this.alive;}};
t.clips=[clip,clip2];
::PBench.TestTraceLine=function(start,end,ignore):(t) {
    local hit=1.0;
    foreach (candidate in t.clips) {
        if (!candidate.alive) continue;
        local range=::PBench.Entity.RayAabbRange(start,end,candidate.mins,candidate.maxs);
        if (range!=null && range.enter<hit) hit=range.enter;
    }
    if (t.wall && start.x<80 && end.x>80) {
        local wall=(80-start.x)/(end.x-start.x);
        if (wall<hit) hit=wall;
    }
    return hit;
};
local start=Vector(0,0,0), end=Vector(100,0,0);
local traceContext=::PBench.Entity.CreateTraceContext();
check(traceContext.clips==null && t.scans==0, "context must be lazy");
check(::PBench.Entity.TransparentTraceClear(start,Vector(0,100,0),null,1,8,traceContext), "clear ray");
check(t.scans==0 && t.boundsReads==0, "clear ray must not scan clips");
for (local i=0; i<5; i+=1)
    check(::PBench.Entity.TransparentTraceClear(start,end,null,1,8,traceContext), "two transparent clips");
check(t.scans==1 && t.boundsReads==4, "many rays/skips must share one scan and bbox reads");
t.wall=true;
check(!::PBench.Entity.TransparentTraceClear(start,end,null,1,8,traceContext), "wall behind glass");
check(t.scans==1 && t.boundsReads==4, "wall path reuses same bounds");
t.wall=false;
check(!::PBench.Entity.TransparentTraceClear(start,end,null,1,0,traceContext), "skip budget preserved");
clip.alive=false; clip2.alive=false;
check(::PBench.Entity.FindTransparentClipAtTraceHit(Vector(20,0,0),start,end,64,2,traceContext)==null,
      "deleted cached handles must be ignored");
clip.alive=true; clip.mins=Vector(40,-5,-5); clip.maxs=Vector(45,5,5);
local refreshed=::PBench.Entity.CreateTraceContext();
local hit=::PBench.Entity.FindTransparentClipAtTraceHit(Vector(40,0,0),start,end,64,2,refreshed);
check(hit!=null && hit.ent==clip && fabs(hit.range.enter-0.38)<0.00001, "next batch sees moved clip");
check(t.scans==2 && t.boundsReads==8, "next batch refreshes bounds");
t.clips=[];
local empty=::PBench.Entity.CreateTraceContext();
for(local i=0;i<3;i+=1)
    check(::PBench.Entity.FindTransparentClipAtTraceHit(Vector(40,0,0),start,end,64,2,empty)==null,
          "empty scene");
check(t.scans==3, "empty clip list must also be cached");

// Portal entry and exit must share the same direct-visibility batch context.
t.clips=[clip];
local oldAperture=::PBench.Entity.IsPointOnPortalAperture;
::PBench.Entity.IsPointOnPortalAperture=function(point,portal) {return fabs(point.x-80)<0.01;};
t.wall=true;
local portalContext=::PBench.Entity.CreateTraceContext();
local portalHit=::PBench.Entity.TransparentTraceToPortal(start,end,null,{},1,8,portalContext);
check(portalHit!=null && fabs(portalHit.x-80)<0.01, "portal entry after glass");
check(t.scans==4, "portal path scans once");
check(::PBench.Entity.TransparentTraceClear(Vector(81,0,0),end,null,1,8,portalContext), "portal exit");
check(t.scans==4, "portal exit shares context");
::PBench.Entity.IsPointOnPortalAperture=oldAperture;
t.wall=false;

// Direct surface checks for several targets share the visibility context too.
local oldEyePosition=::PBench.PlayerView.GetEyePosition;
::PBench.PlayerView.GetEyePosition=function(player){return Vector(0,0,0);};
local visibilityContext=::PBench.Entity.BuildVisibilityContext(90,4096,1,1,player);
local surface=[[Vector(100,-1,-1),Vector(100,1,-1),Vector(100,1,1),Vector(100,-1,1)]];
t.wall=true;
local scanBeforeSurface=t.scans;
check(!::PBench.SurfaceVisibility.IsVisible(surface,visibilityContext), "wall occludes surface");
check(!::PBench.SurfaceVisibility.IsVisible(surface,visibilityContext), "wall occludes next surface");
check(t.scans==scanBeforeSurface+1, "all surface samples and targets share one scan");
::PBench.PlayerView.GetEyePosition=oldEyePosition;
t.wall=false;

// The real segmentation entry point must refresh between console batches.
local corners=[]; for(local i=0;i<8;i+=1) corners.append(Vector(0,0,0));
::PBench.Segmentation.Snapshot={token="test",scene=false,time=Time(),player=player,
    eye=start,by_index={[1]={synthetic=true,corners=corners}}};
local oldError=::PBench.Segmentation.Error;
::PBench.Segmentation.Error=function(e){throw e;};
local before=t.scans;
::PBench.Segmentation.Trace("test",[[1,[[100,0,0],[100,1,0]]]]);
check(t.scans==before+1, "segmentation batch scans once");
clip.mins=Vector(70,-5,-5); clip.maxs=Vector(75,5,5);
::PBench.Segmentation.Trace("test",[[1,[[100,0,0],[100,1,0]]]]);
check(t.scans==before+2, "next segmentation call refreshes bounds");
::PBench.Segmentation.Error=oldError;
::PBench.Entity.GetAbsBBoxMins=oldMins; ::PBench.Entity.GetAbsBBoxMaxs=oldMaxs;

// Compare precomputed coordinates with the previous scalar-triple formula.
::PBench.Volume.Register("axis",Vector(0,0,0),Vector(10,0,0),Vector(0,10,0),Vector(0,0,10));
::PBench.Volume.Register("rotated",Vector(10,-20,30),Vector(20,-10,30),Vector(0,-10,30),Vector(10,-20,50));
::PBench.Volume.Register("left",Vector(0,0,0),Vector(-10,0,0),Vector(0,10,0),Vector(0,0,10));
::PBench.Volume.Register("skew",Vector(2,3,4),Vector(12,4,5),Vector(4,13,6),Vector(3,5,14));
::PBench.Volume.Register("degenerate",Vector(0,0,0),Vector(0,0,0),Vector(0,10,0),Vector(0,0,10));
check(::PBench.Volume.PointCoords("degenerate",start)==null, "degenerate volume");
check(::PBench.Volume.PointCoords("unknown",start)==null && ::PBench.Volume.PointCoords("axis",null)==null,
      "missing volume/point");
foreach (point in [Vector(0,0,0),Vector(10,10,10),Vector(0,5,5),Vector(10,5,5)])
    check(::PBench.Volume.IsPointInside("axis",point), "inclusive boundary");
check(!::PBench.Volume.IsPointInside("axis",Vector(10.001,5,5)), "outside boundary");
local cross=::PBench.Volume.Cross;
::PBench.Volume.Cross=function(a,b):(t,cross) {t.crossCalls+=1; return cross(a,b);};
foreach (id in ["axis","rotated","left","skew"]) {
    local item=::PBench.Volume.Items[id];
    foreach (u in [-0.1,0.0,0.25,0.75,1.0,1.1])
    foreach (v in [-0.1,0.0,0.25,0.75,1.0,1.1])
    foreach (w in [-0.1,0.0,0.25,0.75,1.0,1.1]) {
        local point=item.corner+item.a*u+item.b*v+item.c*w;
        local rel=point-item.corner;
        local actual=::PBench.Volume.PointCoords(id,point);
        check(fabs(actual.u-rel.Dot(cross(item.b,item.c))/item.denom)<0.00001
            && fabs(actual.v-item.a.Dot(cross(rel,item.c))/item.denom)<0.00001
            && fabs(actual.w-item.a.Dot(cross(item.b,rel))/item.denom)<0.00001,
            "precomputed coordinates differ from reference");
    }
}
check(t.crossCalls==0, "point queries must perform no cross products");
::PBench.Volume.Cross=cross;
::PBench.Volume.Register("axis",Vector(100,0,0),Vector(110,0,0),Vector(100,10,0),Vector(100,0,10));
check(!::PBench.Volume.IsPointInside("axis",Vector(5,5,5))
    && ::PBench.Volume.IsPointInside("axis",Vector(105,5,5)), "re-register rebuilds coordinate basis");
printl("__QUERY_EFFICIENCY_TESTS_PASSED__ checks="+summary.checks);
