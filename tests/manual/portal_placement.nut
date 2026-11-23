// Compiled only in a unique namespace by test_portal_placement.py.
::PBench <- {Test={portals=[], proxy=null, creates=0, events=[], time=0.0}};
::PBench.Test.NewProxy <- function() {
    local scope={}, outputs=[];
    return {
        scope=scope, outputs=outputs,
        ValidateScriptScope=function(){return true;},
        GetScriptScope=function():(scope){return scope;},
        __KeyValueFromString=function(k,v):(outputs){outputs.append({name=k,value=v});}
    };
};
::PBench.Test.proxy=::PBench.Test.NewProxy();
::PBench.Test.Entities <- {
    FindByClassname=function(prev,classname) {
        local test=::PBench.Test;
        if(classname=="logic_playerproxy")return prev==null?test.proxy:null;
        if(classname!="prop_portal")return null;
        for(local i=0;i<test.portals.len();i+=1)
            if(prev==null || (i>0 && test.portals[i-1]==prev))return test.portals[i];
        return null;
    },
    CreateByClassname=function(classname) {
        if(classname!="logic_playerproxy")throw "unexpected entity creation: "+classname;
        ::PBench.Test.creates+=1;
        ::PBench.Test.proxy=::PBench.Test.NewProxy();
        return ::PBench.Test.proxy;
    }
};
::PBench.Test.Fire <- function(a,b,c,d,e,f){throw "unexpected live I/O";};
::PBench.Test.PPMod <- {onportal=function(callback){}};
::PBench.Entity <- {
    GetIndex=function(e){return e.index;}, GetClassname=function(e){return e.classname;},
    GetName=function(e){return "";}, GetOrigin=function(e){return e.origin;},
    GetAngles=function(e){return Vector(0,0,0);}
};
// PRODUCTION_MODULES
local check=function(ok,message){if(!ok)throw "placement regression: "+message;};
local test=::PBench.Test;
::PBench.PrintEventJson=function(json){::PBench.Test.events.append(json);};
::PBench.Runtime <- {Now=function(){return ::PBench.Test.time;}};
::PBench.Plane.Items={left={},right={}};
::PBench.Plane.SetEntityValue=function(a,b,c,d){};
::PBench.Plane.FindPlanesForPoint=function(p){return [p.x<200?"left":"right"];};
local portal=function(color,index,x) {
    return {index=index,classname="prop_portal",origin=Vector(x,0,0),
        GetModelName=function():(color){return color==1?"models/portals/portal1.mdl":"models/portals/portal2.mdl";}};
};
local emit=function(name) {
    foreach(entry in ::PBench.Test.proxy.outputs) {
        if(entry.name!=name)continue;
        local start=entry.value.find("RunScriptCode\x001B")+14;
        local end=entry.value.find("\x001B",start);
        compilestring(entry.value.slice(start,end))();
    }
};
check(test.creates==0,"reuse map proxy");
check(test.proxy.outputs.len()==2,"register both native success outputs before any portal exists");
check(test.events.len()==0 && ::PBench.Portal.State.by_color.len()==0,"setup must not invent placements");
for(local i=0;i<3;i+=1)::PBench.Portal.Output.Setup(false);
check(test.proxy.outputs.len()==2,"setup must be idempotent");
printl("PASS reuse proxy and register success outputs once before portal discovery");

local blue=portal(1,34,100), orange=portal(2,49,300);
test.portals.append(blue);
emit("OnPrimaryPortalPlaced");
check(test.events.len()==1,"first blue must emit exactly once");
check(test.events[0].find("OnPlacedSuccessfully")!=null,"retain event schema");
check(test.events[0].find("\"portal_color\":\"blue\"")!=null,"blue identity");
check(::PBench.Portal.State.by_color[1].lifecycle=="placed","first blue stores native evidence");
check(::PBench.Plane.HasPortalOn("left"),"first blue updates plane predicate");
check(!::PBench.Plane.HasPortalOn("right"),"orange not yet placed");
printl("PASS cold first blue placement updates event, lifecycle, and plane predicate");

test.portals.append(orange);
emit("OnSecondaryPortalPlaced");
check(test.events.len()==2,"first orange must emit exactly once");
check(test.events[1].find("\"portal_color\":\"orange\"")!=null,"orange identity");
check(::PBench.Plane.HasPortalOn("right"),"first orange updates plane predicate");
check(::PBench.Portal.State.pair_linked==null,"placement must not invent link truth");
printl("PASS cold first orange placement updates event and preserves unknown link");

::PBench.Portal.Output.OnPlaced({portal=blue,color=1,first=true});
::PBench.Portal.Output.OnPlaced({portal=blue,color=1,first=false});
check(test.events.len()==2,"discovery and retired ppmod callbacks must not duplicate native events");
emit("OnFiredPortal1");
check(test.events.len()==2,"shot output alone is not a successful placement");
printl("PASS entity discovery, old callbacks, and firing alone cannot emit placements");

::PBench.PredicateExpr.EvalPredicate=function(expr){return ::PBench.Plane.HasPortalOn(expr[0]);};
local expr=["for",1.0,["and",["left","HasPortalOn"],["right","HasPortalOn"]]];
foreach(row in [[0.0,false],[0.5,false],[1.0,true]]) {
    test.time=row[0];::PBench.PredicateExpr.BeginTick();
    check(::PBench.PredicateExpr.Eval(expr,"walls")==row[1],"first placements must start continuous timer");
    ::PBench.PredicateExpr.EndTick();
}
printl("PASS first placements drive compound HasPortalOn for one second");

blue.origin=Vector(400,0,0);
emit("OnPrimaryPortalPlaced");
check(test.events.len()==3,"reopening emits exactly one new event");
check(!::PBench.Plane.HasPortalOn("left"),"moving portal clears old plane");
check(test.events[2].find("\"placed_on_planes\":[\"right\"]")!=null,"new relation in event");
printl("PASS reopening records one event and moves the plane relation");

local count=test.events.len();
test.portals.append(portal(1,70,500));
check(!::PBench.Portal.Output.OnPlaced(1),"ambiguous same-color candidates must not be guessed");
check(test.events.len()==count,"ambiguous candidate must not emit");
test.portals.pop();
test.portals.append(portal(1,71,0));
check(::PBench.Portal.Output.OnPlaced(1),"origin remnants must not mask unique placed candidate");
test.portals.pop();
printl("PASS ambiguous candidates are rejected and origin remnants are ignored");

::PBench.Portal.DeactivateAll();
check(!::PBench.Plane.HasPortalOn("right"),"fizzle clears plane truth despite residual entities");
count=test.events.len();
::PBench.Portal.Output.OnPlaced({portal=blue,color=1,first=true});
check(test.events.len()==count && ::PBench.Portal.State.by_color[1].presence==false,
    "discovery cannot resurrect a fizzled remnant");
emit("OnPrimaryPortalPlaced");
check(test.events.len()==count+1 && ::PBench.Portal.State.by_color[1].presence==true,
    "native reopening restores fizzled blue");
check(::PBench.Portal.State.by_color[2].presence==false,"reopening blue must not resurrect orange");
printl("PASS fizzle evidence survives discovery and only a native placement restores that color");

test.ReloadPortal();
check(test.proxy.outputs.len()==2,"module reload must not accumulate proxy outputs");
count=test.events.len();
check(::PBench.Portal.State.by_color.len()==0,"reload does not assume existing portals are placed");
::PBench.Portal.Output.OnPlaced({portal=blue,color=1,first=true});
check(test.events.len()==count,"late discovery cannot resurrect a remnant");
emit("OnPrimaryPortalPlaced");
check(test.events.len()==count+1,"existing output calls reloaded handler exactly once");
printl("PASS reload preserves single output registration without replaying existing entities");

test.proxy=null;
check(::PBench.Portal.Output.Setup(false)==1 && test.creates==1,"missing proxy must be created");
check(::PBench.Portal.Output.Setup(false)==0 && test.creates==1,"created proxy reused");
check(test.proxy.outputs.len()==2,"new proxy gets both outputs");
printl("PASS create one proxy when the map has none");
printl("__PORTAL_PLACEMENT_TESTS_PASS__");
