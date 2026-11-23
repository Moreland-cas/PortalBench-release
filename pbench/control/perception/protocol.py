"""Instance protocol markers, class catalog, and response validation.

Shared vocabulary layer for the controller, the optional extended skills,
and the environment observation tooling; it depends only on the stdlib.
"""

import json
from typing import Any, Sequence

from pbench.profile import profile_section


class SegmentationQuerySuspended(RuntimeError):
    """The engine interrupted a query; its partial payload must be discarded."""


# Public semantic names are deliberately decoupled from Source classnames.
_OBJECT_TYPE_BY_CLASSNAME = {
    "prop_weighted_cube": "weighted_cube",
    "prop_monster_box": "franken_cube",
    "npc_portal_turret_floor": "turret",
    "prop_floor_button": "floor_button",
    "prop_floor_cube_button": "cube_button",
    "prop_floor_ball_button": "sphere_button",
    "prop_button": "pedestal_button",
    "prop_laser_catcher": "laser_catcher",
    "prop_laser_relay": "laser_relay",
    "trigger_portal_cleanser": "fizzler",
    "prop_testchamber_door": "test_chamber_door",
    "prop_portal": "uncertain_portal",
    "projected_wall_entity": "light_bridge",
    "trigger_tractorbeam": "tractor_beam",
    "player": "player",
    "pbench_plane": "shootable_plane",
    "pbench_volume": "checkpoint_volume",
    "trigger_hurt": "laser_field",
    "env_portal_laser": "laser_emitter",
    "prop_wall_projector": "bridge_emitter",
    "prop_tractor_beam": "beam_emitter",
    "trigger_catapult": "faith_plate",
    # Annotated dropper clips; shape-matched glass/grate panes ride the wire
    # as the barrier pseudo-classname (see MatchClipShape).
    "func_clip_vphysics": "gel_dropper",
    "barrier": "barrier",
    "prop_dynamic": "dynamic_prop",
    "func_brush": "brush",
    "func_door_rotating": "flip_panel",
    "func_movelinear": "moving_platform",
    # Puzzle-maker stairs, recognized on the wire by their targetname prefix;
    # see the func_door gate in Segmentation.Add.
    "func_door": "stair",
}

# Puzzle-maker targetname fragments refine generic classnames whose engine
# class carries no gameplay meaning. Matched case-insensitively per classname.
_TARGETNAME_SEMANTIC_RULES = (
    ("prop_dynamic", "cubedropper", "cube_dropper"),
    ("func_brush", "clearpanel", "glass_panel"),
    # Checked before "entrance_door" so the airlock door cannot fall through
    # to the generic entrance rule on unrelated maps.
    ("prop_testchamber_door", "entrance_airlock_door", "pre_entrance_door"),
    ("prop_testchamber_door", "entrance_door", "entrance_door"),
    ("prop_testchamber_door", "exit_door", "exit_door"),
)

# prop_weighted_cube covers every carryable cube variant; the model path is
# the only engine-side discriminator. Unknown models keep the base class.
# Matched case-insensitively per classname.
_MODEL_SEMANTIC_RULES = {
    "prop_weighted_cube": {
        "models/props/reflection_cube.mdl": "reflection_cube",
        "models/props_gameplay/mp_ball.mdl": "sphere_cube",
    },
}

# prop_portal subdivides by color and link state: the model path carries the
# color (mirroring the BlueModelName/OrangeModelName constants in
# pbench/device/portal), and the segmentation wire's portal_pair_active
# carries confirmed pair connectivity only when this portal's presence is
# known. Unknown presence, connectivity or color uses the "uncertain_portal" class.
_PORTAL_MODEL_COLORS = {
    "models/portals/portal1.mdl": "blue",
    "models/portals/portal2.mdl": "orange",
}

PORTAL_SEMANTIC_CLASSES = frozenset({
    "active_blue_portal",
    "active_orange_portal",
    "inactive_blue_portal",
    "inactive_orange_portal",
})


def semantic_class_for(
    classname: str, targetname: str | None = None, model: str | None = None,
    portal_pair_active: bool | None = None,
) -> str:
    """Resolve the public semantic class from classname, targetname, and model."""
    if targetname:
        for scope, fragment, semantic_class in _TARGETNAME_SEMANTIC_RULES:
            if classname == scope and fragment in targetname.lower():
                return semantic_class
    if model:
        semantic_class = _MODEL_SEMANTIC_RULES.get(classname, {}).get(
            model.lower())
        if semantic_class is not None:
            return semantic_class
    if classname == "prop_portal" and portal_pair_active is not None:
        color = _PORTAL_MODEL_COLORS.get((model or "").lower())
        if color is not None:
            prefix = "active" if portal_pair_active else "inactive"
            return f"{prefix}_{color}_portal"
    return _OBJECT_TYPE_BY_CLASSNAME.get(classname, classname)


# All standard chamber doors, including the spawn-side airlock, are public.
PERCEPTION_EXCLUDED_SEMANTIC_CLASSES = frozenset()


def all_semantic_classes() -> frozenset[str]:
    """Every public semantic class, including targetname and model refinements.

    Excludes the classes that never enter the public perception payload, so
    protocol builders can enumerate the agent-facing vocabulary from here
    instead of reading the internal classname tables.
    """
    return frozenset(
        (set(_OBJECT_TYPE_BY_CLASSNAME.values())
         | {rule[2] for rule in _TARGETNAME_SEMANTIC_RULES}
         | {name for rules in _MODEL_SEMANTIC_RULES.values()
            for name in rules.values()}
         | PORTAL_SEMANTIC_CLASSES)
        - PERCEPTION_EXCLUDED_SEMANTIC_CLASSES
    )


PORTAL_TRAVERSABLE_MARKER = "__PBENCH_PORTAL_TRAVERSABLE__"
# OnStartTouchPortal probe: true when the color's claimed position still
# holds a portal the engine recognizes (rendered), linked or not.
PORTAL_TOUCH_MARKER = "__PBENCH_PORTAL_TOUCH__"


# Shared perception calibration.
_PERCEPTION_PROFILE = profile_section(
    "perception",
    fields=frozenset({
        "walk_speed_units_per_s", "max_distance",
    }),
)
WALK_SPEED_UNITS_PER_S = _PERCEPTION_PROFILE["walk_speed_units_per_s"]
# Entity visibility ray ceiling shared by every query default.
PERCEPTION_MAX_DISTANCE = _PERCEPTION_PROFILE["max_distance"]


# Single source of truth for instance class support and default selection.
_INSTANCE_BBOX_CLASSNAMES = (
    "prop_weighted_cube",
    "prop_monster_box",
    "npc_portal_turret_floor",
    "prop_floor_button",
    "prop_floor_cube_button",
    "prop_floor_ball_button",
    "prop_button",
    "prop_laser_catcher",
    "prop_laser_relay",
    "trigger_portal_cleanser",
    "prop_testchamber_door",
    "prop_portal",
    "projected_wall_entity",
    "trigger_tractorbeam",
    "player",
    "pbench_plane",
    "pbench_volume",
    "trigger_hurt",
    "env_portal_laser",
    "prop_wall_projector",
    "prop_tractor_beam",
    "trigger_catapult",
    "func_clip_vphysics",
    "prop_dynamic",
    "func_brush",
    "func_door_rotating",
    "func_movelinear",
    "func_door",
    "barrier",
)


_INSTANCE_BBOX_CLASSNAME_SET = frozenset(_INSTANCE_BBOX_CLASSNAMES)


# The camera's own entity is available only through an explicit request.
_DEFAULT_INSTANCE_BBOX_CLASSNAMES = tuple(
    classname
    for classname in _INSTANCE_BBOX_CLASSNAMES
    if classname != "player"
)


SUPPORTED_INSTANCE_CLASSNAMES = _INSTANCE_BBOX_CLASSNAMES


DEFAULT_INSTANCE_CLASSNAMES = _DEFAULT_INSTANCE_BBOX_CLASSNAMES


# Split default requests to stay within Source's per-script execution budget.
_DEFAULT_INSTANCE_BBOX_CLASS_BATCH_SIZE = 1


_INSTANCE_BBOX_BATCH_BEGIN = "__PBENCH_INSTANCE_BBOX_BEGIN__"


_INSTANCE_BBOX_BATCH_INSTANCE = "__PBENCH_INSTANCE_BBOX_INSTANCE__"


_INSTANCE_BBOX_BATCH_ERROR = "__PBENCH_INSTANCE_BBOX_ERROR__"


_INSTANCE_BBOX_BATCH_END = "__PBENCH_INSTANCE_BBOX_END__"


_INSTANCE_VISIBILITY_MODES = {
    "all_corners": 0,
    "nearest_corner": 1,
}


def select_instance_bbox_classnames(
    classnames: Sequence[str] | None,
) -> tuple[str, ...]:
    """Return the requested device classnames in caller order.

    ``None`` queries every supported device class except ``player``.  The
    player remains available when explicitly requested.
    Duplicate classnames are harmless but queried only once.
    """
    if classnames is None:
        return _DEFAULT_INSTANCE_BBOX_CLASSNAMES
    if isinstance(classnames, str):
        raise TypeError("classnames must be a sequence of strings, not a string")

    selected: list[str] = []
    seen: set[str] = set()
    for classname in classnames:
        if not isinstance(classname, str):
            raise TypeError(
                "classnames must contain only strings, "
                f"got {classname!r}"
            )
        if classname not in _INSTANCE_BBOX_CLASSNAME_SET:
            supported = ", ".join(_INSTANCE_BBOX_CLASSNAMES)
            raise ValueError(
                f"unsupported instance-bbox classname {classname!r}; "
                f"supported classnames: {supported}"
            )
        if classname not in seen:
            selected.append(classname)
            seen.add(classname)
    return tuple(selected)


def extract_instance_bbox_batch(output: str) -> list[dict[str, Any]]:
    """Extract independently printed entity JSON objects from one batch call."""
    lines = output.splitlines()
    try:
        begin_index = lines.index(_INSTANCE_BBOX_BATCH_BEGIN)
    except ValueError as exc:
        if "Script terminated by SQQuerySuspend" in output:
            raise SegmentationQuerySuspended(
                "instance bbox batch exceeded Source's VScript execution budget "
                "before its begin marker"
            ) from exc
        diagnostic = output.strip()[-1000:]
        raise RuntimeError(
            "instance bbox batch did not emit its begin marker"
            + (f": {diagnostic}" if diagnostic else "")
        ) from exc

    try:
        end_index = lines.index(_INSTANCE_BBOX_BATCH_END, begin_index + 1)
    except ValueError as exc:
        if "Script terminated by SQQuerySuspend" in output:
            raise SegmentationQuerySuspended(
                "instance bbox batch exceeded Source's VScript execution "
                "budget before its end marker; reduce the requested "
                "classnames or project_instance_bboxes batch_size manually"
            ) from exc
        raise RuntimeError(
            "instance bbox batch did not emit its end marker"
        ) from exc

    instances: list[dict[str, Any]] = []
    for line in lines[begin_index + 1 : end_index]:
        if line.startswith(_INSTANCE_BBOX_BATCH_ERROR):
            message = line[len(_INSTANCE_BBOX_BATCH_ERROR) :]
            try:
                payload = json.loads(message)
                detail = payload.get("error", message)
            except json.JSONDecodeError:
                detail = message
            error_type = (SegmentationQuerySuspended
                          if "Script terminated by SQQuerySuspend" in str(detail)
                          else RuntimeError)
            raise error_type(f"instance bbox batch failed: {detail}")
        if not line.startswith(_INSTANCE_BBOX_BATCH_INSTANCE):
            # ppmod or other console diagnostics may be interleaved here.
            continue
        raw_json = line[len(_INSTANCE_BBOX_BATCH_INSTANCE) :]
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "instance bbox batch contains malformed entity JSON: "
                f"{raw_json!r}"
            ) from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"instance bbox entry is not an object: {payload!r}")
        instances.append(payload)

    return instances
