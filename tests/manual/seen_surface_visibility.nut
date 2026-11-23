// Run while paused with the updated Seen module loaded. No real entities are modified.
local check = function(ok, message) { if (!ok) throw message; };
local box = function(x0, x1, y0, y1, z0, z1) {
    local corners=[];
    foreach(x in [x0,x1]) foreach(y in [y0,y1]) foreach(z in [z0,z1])
        corners.append(Vector(x,y,z));
    return ::PBench.SurfaceVisibility.BoxFaces(corners);
};
local context={eye=Vector(0,0,0), basis={forward=Vector(1,0,0),
    right=Vector(0,-1,0),up=Vector(0,0,1)}, half_horizontal_tan=1.0,
    half_vertical_tan=1.0,max_distance=4096.0,trace_tolerance=8.0,player=null};
local savedTrace=::PBench.Entity.TransparentTraceClear;
local savedPortal=::PBench.Entity.IsPointVisibleThroughPortalWithContext;
local savedAllow=::PBench.Seen.AllowPortalVisibility;
local savedPoints=::PBench.Seen.GetCustomGeometryPoints;
local savedLine=::TraceLine;
local savedClip=::PBench.Entity.FindTransparentClipAtTraceHit;
local failure=null;
local calls={trace=0,portal=0,line=0,wall=false};
try {
    check(!::PBench.Seen.AllowPortalVisibility, "portal must default off");
    foreach (height in [10.0,300.0]) {
        local samples=::PBench.SurfaceVisibility.Samples(box(100,120,-300,300,-height,height),context);
        check(samples.len()==8,"long/covering box needs eight samples");
        check((samples[0]-Vector(100,0,0)).Length()<0.01,"center must be on nearest face");
        foreach(p in samples) check(fabs(p.x-100)<0.01 && fabs(p.y)<=100.01
            && fabs(p.z)<=100.01,"sample outside front surface or frustum");
    }
    check(::PBench.SurfaceVisibility.Samples(box(-120,-100,-10,10,-10,10),context).len()==0,
          "behind-camera box must be rejected");
    local plane=[Vector(100,-300,-300),Vector(100,300,-300),
                 Vector(100,300,300),Vector(100,-300,300)];
    check(::PBench.SurfaceVisibility.Samples([plane],context).len()==8,"large plane missing");
    local near=::PBench.SurfaceVisibility.Samples(box(-10,100,-20,20,-20,20),context);
    check(near.len()>0,"near-plane crossing missing");
    foreach(p in near) check(p.x>=0.009 && fabs(p.y)<=p.x+0.01 && fabs(p.z)<=p.x+0.01,
                            "near-plane sample outside frustum");
    local rotated=box(100,120,-30,30,-10,10);
    foreach(face in rotated) for(local i=0;i<face.len();i+=1) {
        local p=face[i];
        face[i]=Vector(0.70710678*(p.x-p.y),0.70710678*(p.x+p.y),p.z);
    }
    check(::PBench.SurfaceVisibility.Samples(rotated,context).len()>0,"rotated box missing");
    ::PBench.Entity.TransparentTraceClear=function(a,b,c,d,maxSkips=8,traceContext=null):(calls) { calls.trace+=1; return true; };
    check(::PBench.SurfaceVisibility.IsVisible([plane],context),"clear plane invisible");
    check(calls.trace==1,"visible sample must short circuit");
    calls.trace=0;
    ::PBench.Entity.TransparentTraceClear=function(a,b,c,d,maxSkips=8,traceContext=null):(calls) { calls.trace+=1; return false; };
    check(!::PBench.SurfaceVisibility.IsVisible([plane],context),"occluded plane visible");
    check(calls.trace==8,"occluded plane must obey eight-ray budget");
    ::PBench.Seen.GetCustomGeometryPoints=function(spec) {
        return [Vector(100,-300,-300),Vector(100,300,-300),
                Vector(100,-300,300),Vector(100,300,300)];
    };
    ::PBench.Entity.IsPointVisibleThroughPortalWithContext=function(p,c,pc):(calls) {
        calls.portal+=1; return true;
    };
    check(!::PBench.Seen.IsCustomGeometryVisible({},context,{}),"portal-only target marked Seen");
    check(calls.portal==0,"disabled portal path executed");
    ::PBench.Seen.AllowPortalVisibility=true;
    check(::PBench.Seen.IsCustomGeometryVisible({},context,{}),"retained portal path broken");
    check(calls.portal==1,"portal fallback did not short circuit");
    ::PBench.Seen.AllowPortalVisibility=false;
    ::PBench.Seen.GetCustomGeometryPoints=function(spec) {
        return [Vector(100,-10,-10),Vector(120,-10,-10),Vector(100,10,-10),
                Vector(100,-10,10),Vector(120,10,-10),Vector(120,-10,10),
                Vector(100,10,10),Vector(120,10,10)];
    };
    ::PBench.Entity.TransparentTraceClear=function(a,b,c,d,maxSkips=8,traceContext=null) {
        if(fabs(b.x-100)>0.01 || fabs(b.y)>10.01 || fabs(b.z)>10.01)
            throw "volume corner ordering incorrect";
        return true;
    };
    check(::PBench.Seen.IsCustomGeometryVisible({},context,null),"volume surface missing");
    // Exercise the real transparent-trace loop with deterministic collision hits.
    ::PBench.Entity.TransparentTraceClear=savedTrace;
    ::TraceLine=function(a,b,c):(calls) {
        calls.line+=1;
        return calls.line==1 || calls.wall ? 0.2 : 1.0;
    };
    ::PBench.Entity.FindTransparentClipAtTraceHit=function(a,b,c,searchRadius=64.0,bboxPadding=2.0,traceContext=null):(calls) {
        return calls.line==1 ? {range={exit=0.3}} : null;
    };
    check(savedTrace(Vector(0,0,0),Vector(100,0,0),null,1.0),"transparent clip blocks sight");
    check(calls.line==2,"trace must continue beyond transparent clip");
    calls.line=0; calls.wall=true;
    check(!savedTrace(Vector(0,0,0),Vector(100,0,0),null,1.0),"wall behind glass ignored");
}
catch(e) { failure=e; }
::PBench.Entity.TransparentTraceClear=savedTrace;
::PBench.Entity.IsPointVisibleThroughPortalWithContext=savedPortal;
::PBench.Seen.AllowPortalVisibility=savedAllow;
::PBench.Seen.GetCustomGeometryPoints=savedPoints;
::TraceLine=savedLine;
::PBench.Entity.FindTransparentClipAtTraceHit=savedClip;
if(failure!=null) throw failure;
printl("__SEEN_SURFACE_TESTS_PASSED__");
