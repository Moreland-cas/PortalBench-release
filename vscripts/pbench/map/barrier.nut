// Map-level barrier geometry: shape-matched glass/grate pane clips
// merged into filled rectangles. Pure cached geometry with no snapshot
// state; segmentation.nut owns the wire emission (AddBarrierRect), and
// api.nut's movement-blocking trace consumes each rect's box frame.
::PBench.Barrier <- {};

// ---------------------------------------------------------------------------
// Barrier pane merging. Glass and grate panes tile walls as many cell-sized
// brush entities; the payload wants few filled rectangles instead. Panes are
// grouped in one coordinate frame per plane, including panes whose local axes
// are reversed or swapped. Actual pane edges define a nonuniform grid: a
// 130-unit pane may be spaced 128 units from its neighbor. Cover the union of
// occupied cells once, preserving holes and removing duplicate/overlapping
// panes. The cover is cached per map because panes never move.
::PBench.Barrier.BarrierCache <- null;
::PBench.Barrier.BarrierMapName <- "";
::PBench.Barrier.BarrierPlaneTolerance <- 0.001;

::PBench.Barrier._BarrierMeanCorner <- function(corners, a, b, c, d) {
    return (corners[a] + corners[b] + corners[c] + corners[d]) * 0.25;
};

::PBench.Barrier._BarrierPane <- function(corners) {
    if (corners.len() != 8) return null;
    // Wire order is product(x, y, z), with z fastest. The thin axis can
    // be any local axis; MatchClipShape checks sorted extents.
    local thin = ::PBench.Barrier._BarrierMeanCorner(corners, 4, 5, 6, 7)
        - ::PBench.Barrier._BarrierMeanCorner(corners, 0, 1, 2, 3);
    local alongU = ::PBench.Barrier._BarrierMeanCorner(corners, 2, 3, 6, 7)
        - ::PBench.Barrier._BarrierMeanCorner(corners, 0, 1, 4, 5);
    local alongV = ::PBench.Barrier._BarrierMeanCorner(corners, 1, 3, 5, 7)
        - ::PBench.Barrier._BarrierMeanCorner(corners, 0, 2, 4, 6);
    local center = (::PBench.Barrier._BarrierMeanCorner(corners, 0, 1, 2, 3)
        + ::PBench.Barrier._BarrierMeanCorner(corners, 4, 5, 6, 7)) * 0.5;
    local thinLen = ::PBench.Entity.VectorLength(thin);
    local uLen = ::PBench.Entity.VectorLength(alongU);
    local vLen = ::PBench.Entity.VectorLength(alongV);
    if (thinLen <= 0.001 || uLen <= 0.001 || vLen <= 0.001) return null;
    if (uLen < thinLen) {
        local axis = thin; thin = alongU; alongU = axis;
        local size = thinLen; thinLen = uLen; uLen = size;
    }
    if (vLen < thinLen) {
        local axis = thin; thin = alongV; alongV = axis;
        local size = thinLen; thinLen = vLen; vLen = size;
    }
    // Derive the normal from the long edges: subtracting two faces only six
    // units apart amplifies Source float error on rotated, distant panes.
    local n = alongU.Cross(alongV);
    n = n * (1.0 / ::PBench.Entity.VectorLength(n));
    // Canonical sign: flip so the largest-magnitude component is positive,
    // uniting mixed-sign authored normals on the same plane.
    local flip = false;
    if (::PBench.Entity.Abs(n.x) >= ::PBench.Entity.Abs(n.y)
        && ::PBench.Entity.Abs(n.x) >= ::PBench.Entity.Abs(n.z)) {
        flip = n.x < 0.0;
    }
    else if (::PBench.Entity.Abs(n.y) >= ::PBench.Entity.Abs(n.z)) {
        flip = n.y < 0.0;
    }
    else {
        flip = n.z < 0.0;
    }
    if (flip) n = n * -1.0;
    return {
        n = n,
        u = alongU * (1.0 / uLen),
        v = alongV * (1.0 / vLen),
        center = center,
        d = center.Dot(n),
        halfT = thinLen * 0.5,
        corners = corners
    };
};

::PBench.Barrier._BarrierPanes <- function() {
    local panes = [];
    local ent = null;
    while ((ent = Entities.FindByClassname(ent, "func_clip_vphysics")) != null) {
        if (::PBench.Entity.MatchClipShape(ent) != "barrier") continue;
        local pane = ::PBench.Barrier._BarrierPane(
            ::PBench.Entity.GetWorldBoundingBoxCorners(ent));
        if (pane != null) panes.append(pane);
    }
    return panes;
};

::PBench.Barrier._BarrierGroups <- function(panes) {
    local groups = [];
    foreach (pane in panes) {
        local group = null;
        foreach (candidate in groups) {
            // Sign and 90-degree changes of local axes describe the same
            // rectangular plane. Keep different planes/thicknesses separate
            // rather than widening or shifting their geometry.
            if (candidate.n.Dot(pane.n) > 0.999999
                && (::PBench.Entity.Abs(candidate.u.Dot(pane.u)) > 0.999999
                    || ::PBench.Entity.Abs(candidate.u.Dot(pane.v)) > 0.999999)
                && ::PBench.Entity.Abs(candidate.d - pane.center.Dot(candidate.n))
                    <= ::PBench.Barrier.BarrierPlaneTolerance
                && ::PBench.Entity.Abs(candidate.halfT - pane.halfT)
                    <= ::PBench.Barrier.BarrierPlaneTolerance) {
                group = candidate;
                break;
            }
        }
        if (group == null) {
            group = { n = pane.n, d = pane.d, u = pane.u, v = pane.v,
                halfT = pane.halfT, panes = [] };
            groups.append(group);
        }
        group.panes.append(pane);
    }
    return groups;
};

// Merge only numerical noise in projected boundaries (Source uses floats).
::PBench.Barrier._BarrierEdges <- function(values) {
    values.sort();
    local edges = [];
    foreach (value in values) {
        if (edges.len() == 0 || value - edges[edges.len() - 1] > 0.0001)
            edges.append(value);
    }
    return edges;
};

::PBench.Barrier._BarrierEdgeIndex <- function(edges, value) {
    local lo = 0, hi = edges.len();
    while (lo < hi) {
        local mid = ((lo + hi) / 2).tointeger();
        if (edges[mid] < value - 0.0001) lo = mid + 1;
        else hi = mid;
    }
    return lo;
};

::PBench.Barrier._BarrierLayout <- function(group) {
    local pValues = [], qValues = [], bounds = [];
    foreach (pane in group.panes) {
        local pMin = null, pMax = null, qMin = null, qMax = null;
        foreach (corner in pane.corners) {
            local p = corner.Dot(group.u), q = corner.Dot(group.v);
            if (pMin == null || p < pMin) pMin = p;
            if (pMax == null || p > pMax) pMax = p;
            if (qMin == null || q < qMin) qMin = q;
            if (qMax == null || q > qMax) qMax = q;
        }
        bounds.append({ pMin = pMin, pMax = pMax, qMin = qMin, qMax = qMax });
        pValues.append(pMin); pValues.append(pMax);
        qValues.append(qMin); qValues.append(qMax);
    }
    local pEdges = ::PBench.Barrier._BarrierEdges(pValues);
    local qEdges = ::PBench.Barrier._BarrierEdges(qValues);
    local cells = {};
    foreach (box in bounds) {
        local i0 = ::PBench.Barrier._BarrierEdgeIndex(pEdges, box.pMin);
        local i1 = ::PBench.Barrier._BarrierEdgeIndex(pEdges, box.pMax);
        local j0 = ::PBench.Barrier._BarrierEdgeIndex(qEdges, box.qMin);
        local j1 = ::PBench.Barrier._BarrierEdgeIndex(qEdges, box.qMax);
        for (local j = j0; j < j1; j += 1)
            for (local i = i0; i < i1; i += 1)
                cells.rawset(i + "," + j, true);
    }
    local rects = [];
    for (local j = 0; j < qEdges.len() - 1; j += 1) {
        for (local i = 0; i < pEdges.len() - 1; i += 1) {
            if (!((i + "," + j) in cells)) continue;
            local w = 1;
            while (((i + w) + "," + j) in cells) w += 1;
            local h = 1;
            local canGrow = true;
            while (canGrow) {
                for (local x = 0; x < w; x += 1) {
                    if (!(((i + x) + "," + (j + h)) in cells)) {
                        canGrow = false;
                        break;
                    }
                }
                if (canGrow) h += 1;
            }
            for (local y = 0; y < h; y += 1) {
                for (local x = 0; x < w; x += 1) {
                    cells.rawdelete((i + x) + "," + (j + y));
                }
            }
            rects.append({ pMin = pEdges[i], pMax = pEdges[i + w],
                qMin = qEdges[j], qMax = qEdges[j + h] });
        }
    }
    return { rects = rects };
};

::PBench.Barrier.EnsureRects <- function() {
    local mapName = GetMapName();
    if (::PBench.Barrier.BarrierCache != null
        && ::PBench.Barrier.BarrierMapName == mapName) {
        return ::PBench.Barrier.BarrierCache;
    }
    local rects = [];
    foreach (group in ::PBench.Barrier._BarrierGroups(
        ::PBench.Barrier._BarrierPanes())) {
        local layout = ::PBench.Barrier._BarrierLayout(group);
        foreach (rect in layout.rects) {
            local halfU = (rect.pMax - rect.pMin) * 0.5;
            local halfV = (rect.qMax - rect.qMin) * 0.5;
            local cu = (rect.pMin + rect.pMax) * 0.5;
            local cv = (rect.qMin + rect.qMax) * 0.5;
            local center = group.u * cu + group.v * cv + group.n * group.d;
            local du = group.u * halfU;
            local dv = group.v * halfV;
            local dt = group.n * group.halfT;
            local corners = [];
            foreach (su in [-1.0, 1.0]) {
                foreach (sv in [-1.0, 1.0]) {
                    foreach (st in [-1.0, 1.0]) {
                        corners.append(center + du * su + dv * sv + dt * st);
                    }
                }
            }
            // center + half-axis vectors give the movement-blocking ray trace
            // in api.nut the same box the wire corners describe.
            rects.append({
                name = "barrier" + (rects.len() + 1),
                corners = corners,
                center = center,
                uHalf = du,
                vHalf = dv,
                tHalf = dt
            });
        }
    }
    ::PBench.Barrier.BarrierCache = rects;
    ::PBench.Barrier.BarrierMapName = mapName;
    return rects;
};

