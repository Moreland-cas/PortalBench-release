// Pure evidence-resolution regressions; does not touch entities or portal state.
local cases = [
    { name = "cold_visible_or_fizzled_ambiguous", life = "unknown", touch = true, linked = false, expected = null },
    { name = "placement_confirms_single", life = "placed", touch = true, linked = false, expected = true },
    { name = "fizzle_beats_positive_touch", life = "fizzled", touch = true, linked = false, expected = false },
    { name = "fizzle_beats_stale_link", life = "fizzled", touch = true, linked = true, expected = false },
    { name = "fizzle_survives_unavailable_probe", life = "fizzled", touch = null, linked = null, expected = false },
    { name = "panel_invalidation", life = "placed", touch = false, linked = false, expected = false },
    { name = "cold_detector_negative", life = "unknown", touch = false, linked = false, expected = false },
    { name = "cold_linked_pair", life = "unknown", touch = true, linked = true, expected = true },
    { name = "observed_survives_other_portal_loss", life = "observed", touch = true, linked = false, expected = true },
    { name = "observed_panel_negative", life = "observed", touch = false, linked = false, expected = false },
    { name = "observed_timeout", life = "observed", touch = null, linked = null, expected = null },
    { name = "timeout_is_unknown", life = "placed", touch = null, linked = null, expected = null },
    { name = "no_evidence", life = "unknown", touch = null, linked = null, expected = null }
];
foreach (test in cases) {
    local actual = ::PBench.Portal.ResolveSnapshotPresence(test.life, test.touch, test.linked);
    if (actual != test.expected) throw "portal snapshot regression: " + test.name;
}
// Reproduce late attach to a linked pair followed by loss of the blue portal.
// This uses the same transition and presence decisions as FinishSnapshot.
local transitions = [
    { name = "cold_linked_records_proof", before = "unknown", touch = true, linked = true, after = "observed", presence = true },
    { name = "other_portal_loss_keeps_proof", before = "observed", touch = true, linked = false, after = "observed", presence = true },
    { name = "own_negative_discards_proof", before = "observed", touch = false, linked = false, after = "unknown", presence = false },
    { name = "positive_touch_cannot_restore_discarded_proof", before = "unknown", touch = true, linked = false, after = "unknown", presence = null },
    { name = "unavailable_discards_observed_proof", before = "observed", touch = null, linked = null, after = "unknown", presence = null },
    { name = "unavailable_discards_placement_proof", before = "placed", touch = null, linked = null, after = "unknown", presence = null },
    { name = "placement_keeps_provenance", before = "placed", touch = true, linked = true, after = "placed", presence = true },
    { name = "native_fizzle_blocks_stale_positive", before = "fizzled", touch = true, linked = true, after = "fizzled", presence = false }
];
foreach (test in transitions) {
    local actual = ::PBench.Portal.ResolveSnapshotLifecycle(test.before, test.touch, test.linked);
    if (actual != test.after) throw "portal lifecycle regression: " + test.name;
    if (::PBench.Portal.ResolveSnapshotPresence(actual, test.touch, test.linked) != test.presence)
        throw "portal presence transition regression: " + test.name;
}
local orangeLife = ::PBench.Portal.ResolveSnapshotLifecycle("unknown", true, true);
orangeLife = ::PBench.Portal.ResolveSnapshotLifecycle(orangeLife, true, false);
if (::PBench.Portal.ResolveSnapshotPresence(orangeLife, true, false) != true)
    throw "portal sequential regression: orange remains after blue loss";
printl("__PBENCH_PORTAL_SNAPSHOT_TESTS_PASS__:" + (cases.len() + transitions.len() + 1));
