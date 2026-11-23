"""Geometry lifetime defaults for annotated map assets."""

VOLATILE_CLASSES = frozenset({
    "prop_weighted_cube", "prop_monster_box", "npc_portal_turret_floor",
    "projected_wall_entity", "trigger_hurt", "trigger_portal_cleanser",
    "trigger_tractorbeam", "prop_portal", "func_door",
})
STATIC_CLASSES = frozenset({
    "prop_testchamber_door", "prop_button",
    "prop_floor_button", "prop_floor_cube_button", "prop_floor_ball_button",
    "prop_laser_catcher", "prop_laser_relay", "env_portal_laser",
    "prop_wall_projector", "prop_tractor_beam", "trigger_catapult", "func_clip_vphysics",
})
GEOMETRY_POLICIES = frozenset({"static", "moving", "volatile"})


def geometry_policy(classname: str, alias: str) -> str:
    if classname in VOLATILE_CLASSES:
        return "volatile"
    if classname in STATIC_CLASSES:
        return "static"
    if classname == "prop_dynamic" and "cubedropper" in alias.lower().replace("_", ""):
        return "static"
    return "moving"
