// Execute with the updated map/barrier module loaded. No entities or caches
// are changed. Tests run the production Squirrel geometry, not a Python copy.
local check = function(ok, message) { if (!ok) throw message; };
local pane = function(center, n, u, v, thinAxis = 0) {
    local axes = [n * 3.0, u * 65.0, v * 65.0];
    if (thinAxis != 0) { local a = axes[0]; axes[0] = axes[thinAxis]; axes[thinAxis] = a; }
    local corners = [];
    foreach (x in [-1.0, 1.0]) foreach (y in [-1.0, 1.0]) foreach (z in [-1.0, 1.0])
        corners.append(center + axes[0] * x + axes[1] * y + axes[2] * z);
    return ::PBench.Barrier._BarrierPane(corners);
};
local run = function(name, panes, expectedGroups, expectedRects) : (check) {
    local groups = ::PBench.Barrier._BarrierGroups(panes);
    check(groups.len() == expectedGroups, name + ": wrong plane grouping");
    local count = 0;
    foreach (group in groups) {
        local rects = ::PBench.Barrier._BarrierLayout(group).rects;
        count += rects.len();
        // Independent union oracle: split at every source/output boundary,
        // then compare interior point membership and output multiplicity.
        local sources = [], ps = [], qs = [];
        foreach (p in group.panes) {
            local box = [1000000000.0, -1000000000.0, 1000000000.0, -1000000000.0];
            foreach (c in p.corners) {
                local u = c.Dot(group.u), v = c.Dot(group.v);
                if (u < box[0]) box[0] = u;
                if (u > box[1]) box[1] = u;
                if (v < box[2]) box[2] = v;
                if (v > box[3]) box[3] = v;
                check(fabs(fabs(c.Dot(group.n) - group.d) - group.halfT) < 0.002,
                    name + ": wrong thin axis/plane");
            }
            sources.append(box);
            ps.append(box[0]); ps.append(box[1]);
            qs.append(box[2]); qs.append(box[3]);
        }
        foreach (r in rects) {
            ps.append(r.pMin); ps.append(r.pMax);
            qs.append(r.qMin); qs.append(r.qMax);
        }
        ps.sort(); qs.sort();
        for (local j = 0; j < qs.len() - 1; j += 1) {
            if (qs[j + 1] - qs[j] < 0.002) continue;
            local v = (qs[j] + qs[j + 1]) * 0.5;
            for (local i = 0; i < ps.len() - 1; i += 1) {
                if (ps[i + 1] - ps[i] < 0.002) continue;
                local u = (ps[i] + ps[i + 1]) * 0.5;
                local occupied = false, hits = 0;
                foreach (b in sources)
                    if (u > b[0] && u < b[1] && v > b[2] && v < b[3]) occupied = true;
                foreach (r in rects)
                    if (u > r.pMin && u < r.pMax && v > r.qMin && v < r.qMax) hits += 1;
                check(hits == (occupied ? 1 : 0), name + ": missing, extra, or duplicate coverage");
            }
        }
    }
    check(count == expectedRects, name + ": wrong rectangle count " + count);
    printl("PASS " + name);
};
local n = Vector(1, 0, 0), u = Vector(0, 1, 0), v = Vector(0, 0, 1);
local base = Vector(514, 320, 64);
run("single", [pane(base, n, u, v)], 1, 1);
run("duplicate", [pane(base, n, u, v), pane(base, n, u, v)], 1, 1);
run("130-wide panes / 128 pitch", [pane(base, n, u, v), pane(base + u * 128, n, u, v)], 1, 1);
run("swapped/reversed axes", [pane(base, n, u, v),
    pane(base + u * 128, n * -1, v, u * -1)], 1, 1);
run("thin local Y/Z", [pane(base, n, u, v, 1),
    pane(base + u * 128, n, u, v, 2)], 1, 1);
run("separate planes", [pane(base, n, u, v), pane(base + n * 2, n, u, v)], 2, 2);
run("perpendicular planes", [pane(base, n, u, v), pane(base, u, n, v)], 2, 2);
run("disconnected", [pane(base, n, u, v), pane(base + u * 300, n, u, v)], 1, 2);
local shape = [];
for (local j = 0; j < 3; j += 1) shape.append(pane(base + v * (128 * j), n, u, v));
shape.append(pane(base + u * 128, n, u, v));
run("L preserves missing corner", shape, 1, 2);
shape.append(pane(base + u * 256, n, u, v));
shape.append(pane(base + u * 256 + v * 128, n, u, v));
shape.append(pane(base + u * 256 + v * 256, n, u, v));
run("U preserves hole", shape, 1, 3);
local nr = Vector(1, 2, 3); nr = nr * (1.0 / nr.Length());
local ur = Vector(-2, 1, 0); ur = ur * (1.0 / ur.Length());
local vr = nr.Cross(ur);
run("rotated wall", [pane(base, nr, ur, vr),
    pane(base + ur * 128, nr * -1, vr, ur * -1)], 1, 1);
// Real map 14351967812116318954/1768961552: a 5x4 wall with a
// bottom opening, mixed local axes, and six duplicate brushes.
shape = [];
for (local i = 0; i < 5; i += 1) for (local j = 0; j < 4; j += 1) {
    if (i == 2 && j == 0) continue;
    shape.append(pane(Vector(514, 320 + 128 * i, 64 + 128 * j), n, u, v));
}
for (local i = 3; i < 5; i += 1) for (local j = 1; j < 4; j += 1)
    shape.append(pane(Vector(514, 320 + 128 * i, 64 + 128 * j), n, v, u * -1));
run("14351967812116318954 wall", shape, 1, 3);
check(::PBench.Barrier._BarrierPane([]) == null, "empty geometry must be rejected");
printl("__BARRIER_UNION_TESTS_PASSED__");
