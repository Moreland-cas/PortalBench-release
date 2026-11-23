// Camera-clipped surface sampling for continuous, VM-local visibility checks.
::PBench.SurfaceVisibility <- {};
::PBench.SurfaceVisibility.BoxFaces <- function(corners) {
    if (corners.len() != 8) return [];
    local faces = [];
    foreach (indices in [[0,1,3,2], [4,6,7,5], [0,4,5,1],
                         [2,3,7,6], [0,2,6,4], [1,5,7,3]]) {
        local face = [];
        foreach (i in indices) face.append(corners[i]);
        faces.append(face);
    }
    return faces;
};

::PBench.SurfaceVisibility.Cross <- function(a, b, c) {
    return (b.x-a.x)*(c.y-a.y) - (b.y-a.y)*(c.x-a.x);
};

::PBench.SurfaceVisibility.Hull <- function(points) {
    points.sort(function(a,b) {
        if (a.x != b.x) return a.x < b.x ? -1 : 1;
        return a.y == b.y ? 0 : (a.y < b.y ? -1 : 1);
    });
    local unique = [];
    foreach (p in points) {
        if (unique.len() == 0 || (p-unique.top()).LengthSqr() > 0.000000000001)
            unique.append(p);
    }
    if (unique.len() < 3) return [];
    local result = [];
    for (local side=0; side<2; side+=1) {
        local half = [];
        for (local i=0; i<unique.len(); i+=1) {
            local p = unique[side == 0 ? i : unique.len()-1-i];
            while (half.len() >= 2 && ::PBench.SurfaceVisibility.Cross(
                half[half.len()-2], half.top(), p) <= 0) half.pop();
            half.append(p);
        }
        half.pop();
        result.extend(half);
    }
    return result;
};

::PBench.SurfaceVisibility.Samples <- function(faces, context) {
    if (context == null || faces.len() == 0) return [];
    local localFaces = [];
    local planes = [Vector(0,0,1), Vector(1,0,context.half_horizontal_tan),
        Vector(-1,0,context.half_horizontal_tan), Vector(0,1,context.half_vertical_tan),
        Vector(0,-1,context.half_vertical_tan)];
    foreach (face in faces) {
        local polygon = [];
        foreach (p in face) {
            local d = p-context.eye;
            polygon.append(Vector(d.Dot(context.basis.right), d.Dot(context.basis.up),
                                  d.Dot(context.basis.forward)));
        }
        localFaces.append(polygon);
    }
    // Cheap conservative rejection before allocating clipped polygons.
    for (local k=0; k<planes.len(); k+=1) {
        local outside = true;
        foreach (face in localFaces) foreach (p in face)
            if (planes[k].Dot(p) >= (k == 0 ? 0.01 : 0.0)) outside = false;
        if (outside) return [];
    }
    local triangles = [];
    local projected = [];
    foreach (face in localFaces) {
        local polygon = face;
        for (local k=0; k<planes.len(); k+=1) {
            local clipped = [];
            for (local i=0; i<polygon.len(); i+=1) {
                local a=polygon[i], b=polygon[(i+1)%polygon.len()];
                local da=planes[k].Dot(a)-(k == 0 ? 0.01 : 0.0);
                local db=planes[k].Dot(b)-(k == 0 ? 0.01 : 0.0);
                if (da >= 0) clipped.append(a);
                if ((da < 0) != (db < 0)) clipped.append(a+(b-a)*(da/(da-db)));
            }
            polygon = clipped;
        }
        local screen = [];
        foreach (p in polygon) {
            local q=Vector(p.x/p.z,p.y/p.z,0);
            screen.append(q);
            projected.append(q);
        }
        for (local i=1; i<polygon.len()-1; i+=1)
            triangles.append({screen=[screen[0],screen[i],screen[i+1]],
                              depth=[polygon[0].z,polygon[i].z,polygon[i+1].z]});
    }
    local hull = ::PBench.SurfaceVisibility.Hull(projected);
    if (hull.len() < 3) return [];
    // Area centroid is stable when float rounding retains collinear hull vertices.
    local center=Vector(0,0,0), areaSum=0.0;
    for (local i=0; i<hull.len(); i+=1) {
        local a=hull[i], b=hull[(i+1)%hull.len()];
        local weight=a.x*b.y-b.x*a.y;
        center+=(a+b)*weight;
        areaSum+=weight;
    }
    if (fabs(areaSum) < 0.000000000001) return [];
    center*=1.0/(3.0*areaSum);
    local pool=[center];
    for (local i=0; i<hull.len(); i+=1) {
        pool.append(center*0.2+hull[i]*0.8);
        pool.append(center*0.2+(hull[i]+hull[(i+1)%hull.len()])*0.4);
    }
    local candidates=[];
    foreach (p in pool) {
        local depth=null;
        foreach (tri in triangles) {
            local a=tri.screen[0], b=tri.screen[1], c=tri.screen[2];
            local area=::PBench.SurfaceVisibility.Cross(a,b,c);
            if (fabs(area) < 0.00000000000001) continue;
            local u=::PBench.SurfaceVisibility.Cross(p,b,c)/area;
            local v=::PBench.SurfaceVisibility.Cross(a,p,c)/area;
            local w=::PBench.SurfaceVisibility.Cross(a,b,p)/area;
            if (u < -0.000001 || v < -0.000001 || w < -0.000001) continue;
            local z=1.0/(u/tri.depth[0]+v/tri.depth[1]+w/tri.depth[2]);
            if (depth == null || z < depth) depth=z;
        }
        if (depth == null) continue;
        local delta=(context.basis.right*p.x+context.basis.up*p.y+context.basis.forward)*depth;
        if (delta.LengthSqr() <= context.max_distance*context.max_distance)
            candidates.append({screen=p,world=context.eye+delta});
    }
    local selected=[], samples=[];
    while (candidates.len() > 0 && samples.len() < 8) {
        local best=0, score=-1.0;
        if (selected.len() > 0) {
            for (local i=0; i<candidates.len(); i+=1) {
                local distance=1000000000000000000000000000000.0;
                foreach (p in selected) {
                    local d=(p-candidates[i].screen).LengthSqr();
                    if (d < distance) distance=d;
                }
                if (distance > score) { score=distance; best=i; }
            }
            if (score < 0.000000000001) break;
        }
        local chosen=candidates.remove(best);
        selected.append(chosen.screen);
        samples.append(chosen.world);
    }
    return samples;
};

::PBench.SurfaceVisibility.IsVisible <- function(faces, context) {
    if (context == null) return false;
    local traceContext = ::PBench.Entity.TraceContextForVisibility(context);
    foreach (point in ::PBench.SurfaceVisibility.Samples(faces, context)) {
        if (::PBench.Entity.TransparentTraceClear(context.eye, point,
            context.player, context.trace_tolerance, 8, traceContext)) return true;
    }
    return false;
};
