from __future__ import annotations

import copy
from pathlib import Path

import pytest

from pbench.maps.core.map_spec import load_map_spec, map_id_to_spec_path, normalize_map_spec
from pbench.maps.core.predicate_expr import PredicateSyntaxError, parse_predicate_expr
from pbench.maps.core.validate_map_spec import validate_file


def test_validator_accepts_source_map_id_override(map_spec_raw, write_yaml):
    map_spec_raw["source_map_id"] = "custom/maps/workshop/test_map"

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.path == "source_map_id"]


def test_normalize_preserves_both_solution_languages(map_spec_raw):
    map_spec_raw.update(plan="中文 {cube}", plan_english="Carry {cube}")

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    assert spec["plan"] == map_spec_raw["plan"]
    assert spec["plan_english"] == map_spec_raw["plan_english"]


@pytest.mark.parametrize("value", [None, 1, ["text"]])
def test_english_plan_must_be_text(map_spec_raw, write_yaml, value):
    map_spec_raw["plan_english"] = value

    assert any(i.severity == "ERROR" and i.path == "plan_english"
               for i in validate_file(write_yaml(map_spec_raw)))
    with pytest.raises(ValueError, match="plan_english"):
        normalize_map_spec(map_spec_raw, map_id="workshop/test_map")


def test_validator_checks_english_plan_references(map_spec_raw, write_yaml):
    map_spec_raw["plan_english"] = "Carry {ghost}"

    assert any(i.severity == "ERROR" and i.path == "plan_english"
               and "ghost" in i.message
               for i in validate_file(write_yaml(map_spec_raw)))


def test_predicate_parser_respects_boolean_precedence():
    assert parse_predicate_expr(
        "(cube, IsHeld) | (button, IsPressed) & !(door, IsFullyOpen)"
    ) == [
        "or",
        ["cube", "IsHeld"],
        ["and", ["button", "IsPressed"], ["not", ["door", "IsFullyOpen"]]],
    ]


def test_predicate_parser_supports_temporal_operators():
    assert parse_predicate_expr("(door, IsFullyOpen) for 1.5") == [
        "for",
        "1.5",
        ["door", "IsFullyOpen"],
    ]
    assert parse_predicate_expr(
        "((entrance, HasPlayerPassed) for 1) "
        "handoff ((exit, HasPlayerPassed) for 2), 0.5"
    ) == [
        "handoff",
        "0.5",
        ["for", "1", ["entrance", "HasPlayerPassed"]],
        ["for", "2", ["exit", "HasPlayerPassed"]],
    ]


def test_predicate_parser_supports_recent_operator():
    assert parse_predicate_expr("((pedestal, IsPressed) recent 3)") == [
        "recent",
        "3",
        ["pedestal", "IsPressed"],
    ]
    assert parse_predicate_expr("!((a, P) recent 0.5) & (b, Q)") == [
        "and",
        ["not", ["recent", "0.5", ["a", "P"]]],
        ["b", "Q"],
    ]


@pytest.mark.parametrize("text", ["(a, P) recent", "(a, P) recent & (b, Q)"])
def test_predicate_parser_rejects_recent_without_seconds(text):
    with pytest.raises(PredicateSyntaxError):
        parse_predicate_expr(text)


def test_predicate_parser_supports_strict_past_once():
    assert parse_predicate_expr(
        "(exit_door, IsFullyOpen) & once (pedestal, IsPressed)"
    ) == [
        "and",
        ["exit_door", "IsFullyOpen"],
        ["once", ["pedestal", "IsPressed"]],
    ]
    assert parse_predicate_expr(
        "once ((button, IsPressed) | !(cube, IsHeld))"
    ) == [
        "once",
        [
            "or",
            ["button", "IsPressed"],
            ["not", ["cube", "IsHeld"]],
        ],
    ]


def test_predicate_parser_rejects_once_without_operand():
    with pytest.raises(PredicateSyntaxError):
        parse_predicate_expr("(door, IsFullyOpen) & once")


def test_normalize_once_resolves_aliases(map_spec_raw):
    map_spec_raw["progress"][0]["predicate"] = (
        "(exit_door, IsFullyOpen) & once (pedestal, IsPressed)"
    )

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    assert spec["progress"][0]["predicates"] == [
        "and",
        ["exit-door", "IsFullyOpen"],
        ["once", ["pedestal-1", "IsPressed"]],
    ]


def test_validator_accepts_once_expression(map_spec_raw, write_yaml):
    map_spec_raw["progress"][0]["predicate"] = (
        "(exit_door, IsFullyOpen) & once (pedestal, IsPressed)"
    )

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_once_vscript_uses_strict_past_state_and_resets_per_life():
    script = (
        Path(__file__).parents[2]
        / "vscripts"
        / "pbench"
        / "task"
        / "predicate_expr.nut"
    ).read_text(encoding="utf-8")
    once_body = script.split('if (name == "once")', 1)[1].split(
        'if (name == "and")', 1
    )[0]
    reset_body = script.split(
        "::PBench.PredicateExpr.Reset <- function", 1
    )[1].split("::PBench.PredicateExpr.BeginTick <- function", 1)[0]

    assert 'name == "once"' in script.split(
        "::PBench.PredicateExpr.IsOp <- function", 1
    )[1].split("::PBench.PredicateExpr.GetPredicateRootForTarget", 1)[0]
    assert once_body.index("local wasTrue") < once_body.index("local child")
    assert once_body.index("local child") < once_body.index("OnceStates.rawset")
    assert "Cache(key, wasTrue)" in once_body
    assert "::PBench.PredicateExpr.OnceStates = {};" in reset_body


def test_recent_vscript_tracks_rising_edges_and_resets_per_life():
    script = (
        Path(__file__).parents[2]
        / "vscripts"
        / "pbench"
        / "task"
        / "predicate_expr.nut"
    ).read_text(encoding="utf-8")
    isop_body = script.split(
        "::PBench.PredicateExpr.IsOp <- function", 1
    )[1].split("::PBench.PredicateExpr.GetPredicateRootForTarget", 1)[0]
    recent_body = script.split('if (name == "recent")', 1)[1].split(
        "return ::PBench.PredicateExpr.Cache(key, false);\n};", 1
    )[0]
    reset_body = script.split(
        "::PBench.PredicateExpr.Reset <- function", 1
    )[1].split("::PBench.PredicateExpr.BeginTick <- function", 1)[0]

    assert 'name == "recent"' in isop_body
    # The edge is sampled before the prev latch is overwritten, and the
    # current tick's rising edge counts (hide the moment the button fires).
    assert recent_body.index("RecentPrev[key]") < recent_body.index("local child")
    assert recent_body.index("local child") < recent_body.index("RecentEdges.rawset")
    assert recent_body.index("local child") < recent_body.index("RecentPrev.rawset")
    assert "age <= seconds" in recent_body
    assert "::PBench.PredicateExpr.RecentEdges = {};" in reset_body
    assert "::PBench.PredicateExpr.RecentPrev = {};" in reset_body


def test_normalize_handoff_resolves_aliases_and_durations(map_spec_raw):
    map_spec_raw["progress"][0]["predicate"] = (
        "((entrance_door, HasPlayerPassed) for 1) "
        "handoff ((exit_door, HasPlayerPassed) for 2), 0.5"
    )

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    assert spec["progress"][0]["predicates"] == [
        "handoff",
        0.5,
        ["for", 1.0, ["entrance-door", "HasPlayerPassed"]],
        ["for", 2.0, ["exit-door", "HasPlayerPassed"]],
    ]


def test_validator_accepts_supported_handoff_shape(map_spec_raw, write_yaml):
    map_spec_raw["progress"][0]["predicate"] = (
        "(((entrance_door, HasPlayerPassed) & !(cube, IsHeld)) for 1) "
        "handoff ((exit_door, HasPlayerPassed) for 2), 0.5"
    )

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_validator_accepts_pedestal_has_been_pressed(map_spec_raw, write_yaml):
    map_spec_raw["progress"][0]["predicate"] = "(pedestal, HasBeenPressed)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


@pytest.mark.parametrize(
    "predicate",
    [
        "(exit_door, HasPlayerPassed) after (entrance_door, HasPlayerPassed)",
        "((entrance_door, HasPlayerPassed) handoff "
        "(exit_door, HasPlayerPassed), -0.1)",
        "(((entrance_door, HasPlayerPassed) for 1) & "
        "((cube, IsHeld) for 1)) handoff (exit_door, HasPlayerPassed), 0.5",
        "((entrance_door, HasPlayerPassed) handoff "
        "(exit_door, HasPlayerPassed), 0.5) for 1",
        "((entrance_door, HasPlayerPassed) handoff "
        "((exit_door, HasPlayerPassed) handoff (cube, IsHeld), 0.2), 0.5",
    ],
)
def test_validator_rejects_removed_or_unsupported_temporal_shapes(
    predicate, map_spec_raw, write_yaml
):
    map_spec_raw["progress"][0]["predicate"] = predicate

    issues = validate_file(write_yaml(map_spec_raw))

    assert [issue for issue in issues if issue.severity == "ERROR"]


def test_handoff_call_search_visits_both_stages(map_spec_raw, write_yaml):
    map_spec_raw["progress"][0]["predicate"] = (
        "(entrance_door, HasPlayerPassed) "
        "handoff (exit_door, HasPlayerPassed), 0.5"
    )
    issues = validate_file(write_yaml(map_spec_raw))
    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_removed_after_list_form_has_explicit_error(map_spec_raw, write_yaml):
    map_spec_raw["progress"][0]["predicate"] = [
        "after",
        ["entrance", "HasPlayerPassed"],
        ["exit", "HasPlayerPassed"],
    ]

    issues = validate_file(write_yaml(map_spec_raw))

    assert any("after" in issue.message and "removed" in issue.message for issue in issues)


@pytest.mark.parametrize(
    "text",
    ["cube, IsHeld", "(cube IsHeld)", "(cube, IsHeld", "'unterminated"],
)
def test_predicate_parser_rejects_invalid_syntax(text):
    with pytest.raises(PredicateSyntaxError):
        parse_predicate_expr(text)


def test_normalize_map_spec_resolves_aliases(map_spec_raw):
    spec = normalize_map_spec(copy.deepcopy(map_spec_raw), map_id="workshop/test_map")
    assert spec["seen"][0] == {
        "id": "cube",
        "targetname": "cube-1",
        "classname": "prop_weighted_cube",
        "entity_index": 42,
    }
    assert spec["triggers"] == [
        {"targetname": "pedestal-1", "output": "OnPressed"}
    ]
    assert spec["progress"][1]["predicates"] == ["exit-door", "HasPlayerPassed"]


def test_normalize_active_when_resolves_aliases(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = "!(pedestal, IsPressed)"
    map_spec_raw["geometry"] = {
        "gel_wall": {
            "type": "plane",
            "corner": [0.0, 0.0, 0.0],
            "u_corner": [128.0, 0.0, 0.0],
            "v_corner": [0.0, 128.0, 0.0],
            "active_when": "once (pedestal, IsPressed)",
        },
    }

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    entities = {item["targetname"]: item for item in spec["entities"]}
    assert entities["cube-1"]["active_when"] == [
        "not", ["pedestal-1", "IsPressed"],
    ]
    assert spec["geometry"][0]["targetname"] == "gel_wall"
    assert spec["geometry"][0]["active_when"] == [
        "once", ["pedestal-1", "IsPressed"],
    ]


def test_normalize_active_when_accepts_literal_false(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = False

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    entities = {item["targetname"]: item for item in spec["entities"]}
    assert entities["cube-1"]["active_when"] is False


def test_normalize_recent_resolves_aliases_and_duration(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = "!((pedestal, IsPressed) recent 3)"

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    entities = {item["targetname"]: item for item in spec["entities"]}
    assert entities["cube-1"]["active_when"] == [
        "not", ["recent", 3.0, ["pedestal-1", "IsPressed"]],
    ]


def test_normalize_recent_rejects_negative_duration(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = "((pedestal, IsPressed) recent -1)"

    with pytest.raises(ValueError, match="recent"):
        normalize_map_spec(map_spec_raw, map_id="workshop/test_map")


def test_normalize_recent_rejects_non_numeric_duration(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = "((pedestal, IsPressed) recent x)"

    with pytest.raises(ValueError):
        normalize_map_spec(map_spec_raw, map_id="workshop/test_map")


@pytest.mark.parametrize("value", [3, ["pedestal", "IsPressed"], None])
def test_normalize_active_when_rejects_invalid_types(map_spec_raw, value):
    map_spec_raw["entities"]["cube"]["active_when"] = value

    with pytest.raises(TypeError, match="active_when"):
        normalize_map_spec(map_spec_raw, map_id="workshop/test_map")


def _add_gated_plane(map_spec_raw):
    map_spec_raw["geometry"] = {
        "gel_wall": {
            "type": "plane",
            "corner": [0.0, 0.0, 0.0],
            "u_corner": [128.0, 0.0, 0.0],
            "v_corner": [0.0, 128.0, 0.0],
            "active_when": "once (pedestal, IsPressed)",
        },
    }
    map_spec_raw["seen"].append("gel_wall")
    map_spec_raw["triggers"].append(
        {"target": "gel_wall", "output": "OnStartTouchPortal"}
    )


def test_validator_accepts_active_when_predicate(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = "!(pedestal, IsPressed)"
    _add_gated_plane(map_spec_raw)

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_validator_accepts_recent_gate_window(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = "!((pedestal, IsPressed) recent 3)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_validator_rejects_recent_without_duration(map_spec_raw, write_yaml):
    # The parser only attaches seconds as a trailing IDENT, so a bare recent
    # parses as a call target; the validator must reject the dangling shape.
    map_spec_raw["entities"]["cube"]["active_when"] = "((pedestal, IsPressed) recent) | (cube, IsHeld)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(issue.severity == "ERROR" for issue in issues)


def test_validator_rejects_active_when_unknown_reference(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = "(missing_button, IsPressed)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(
        issue.severity == "ERROR"
        and issue.path == "entities.cube.active_when.target"
        for issue in issues
    )


def test_normalize_active_when_keeps_progress_reference(map_spec_raw):
    map_spec_raw["entities"]["cube"]["active_when"] = (
        "(progress, IsDone, solved) & !(pedestal, IsPressed)"
    )

    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    entities = {item["targetname"]: item for item in spec["entities"]}
    assert entities["cube-1"]["active_when"] == [
        "and",
        ["progress", "IsDone", "solved"],
        ["not", ["pedestal-1", "IsPressed"]],
    ]


def test_validator_accepts_progress_reference_gate(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = "!(progress, IsDone, solved)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


@pytest.mark.parametrize("use_ids", [True, False])
def test_progress_predicate_accepts_earlier_dependency(map_spec_raw, write_yaml, use_ids):
    if not use_ids:
        for item in map_spec_raw["progress"]:
            item.pop("id")
    dependency = "entered" if use_ids else "1"
    map_spec_raw["progress"][1]["predicate"] = (
        f"(progress, IsDone, {dependency}) & (exit_door, HasPlayerPassed)"
    )
    issues = validate_file(write_yaml(map_spec_raw))
    assert not [issue for issue in issues if issue.severity == "ERROR"]
    normalized = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")
    assert normalized["progress"][1]["predicates"] == [
        "and", ["progress", "IsDone", dependency],
        ["exit-door", "HasPlayerPassed"],
    ]


@pytest.mark.parametrize("position,target", [(0, "entered"), (0, "solved"), (1, "solved")])
def test_progress_predicate_rejects_self_and_forward_dependencies(
    map_spec_raw, write_yaml, position, target,
):
    map_spec_raw["progress"][position]["predicate"] = (
        f"once (progress, IsDone, {target}) & (exit_door, HasPlayerPassed)"
    )
    issues = validate_file(write_yaml(map_spec_raw))
    assert any(issue.severity == "ERROR" and "self/forward reference" in issue.message
               for issue in issues)


def test_validator_rejects_unknown_progress_reference(map_spec_raw, write_yaml):
    # The fixture registers progress ids "entered" and "solved"; an index
    # reference cannot resolve because RegisterSpec keys by id when present.
    map_spec_raw["entities"]["cube"]["active_when"] = "(progress, IsDone, 1)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(
        issue.severity == "ERROR"
        and issue.path == "entities.cube.active_when.args[0]"
        and "unknown progress index/id" in issue.message
        for issue in issues
    )


def test_validator_rejects_progress_reference_without_argument(
    map_spec_raw, write_yaml
):
    map_spec_raw["entities"]["cube"]["active_when"] = "(progress, IsDone)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(
        issue.severity == "ERROR"
        and issue.path == "entities.cube.active_when.args"
        for issue in issues
    )


def test_validator_rejects_unsupported_progress_predicate(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = "(progress, IsPressed, solved)"

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(
        issue.severity == "ERROR"
        and issue.path == "entities.cube.active_when.predicate"
        for issue in issues
    )


def test_validator_rejects_reserved_progress_alias(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["progress"] = {
        "targetname": "laser-catcher-1",
        "classname": "prop_laser_catcher",
    }

    issues = validate_file(write_yaml(map_spec_raw))

    assert any(
        issue.severity == "ERROR"
        and issue.path == "entities.progress"
        and "reserved" in issue.message
        for issue in issues
    )


def test_validator_accepts_active_when_false_and_warns_on_true(map_spec_raw, write_yaml):
    map_spec_raw["entities"]["cube"]["active_when"] = False
    map_spec_raw["entities"]["pedestal"]["active_when"] = True

    issues = validate_file(write_yaml(map_spec_raw))

    assert not [issue for issue in issues if issue.severity == "ERROR"]
    assert any(
        issue.severity == "WARN" and issue.path == "entities.pedestal.active_when"
        for issue in issues
    )


def test_normalize_map_spec_rejects_map_id_mismatch(map_spec_raw):
    with pytest.raises(ValueError, match="map_id mismatch"):
        normalize_map_spec(map_spec_raw, map_id="workshop/other")


def test_load_map_spec_from_explicit_yaml(map_spec_raw, write_yaml):
    path = write_yaml(map_spec_raw)
    spec = load_map_spec("workshop/test_map", path=path)
    assert spec["map_id"] == "workshop/test_map"
    assert len(spec["progress"]) == 2


def test_load_map_spec_rejects_empty_yaml(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        load_map_spec("workshop/test_map", path=path)


@pytest.mark.parametrize("map_id", ["one-part", "a/b/c", "/map", "workshop/"])
def test_map_id_to_spec_path_rejects_invalid_map_ids(map_id):
    with pytest.raises(ValueError):
        map_id_to_spec_path(map_id)


def test_validator_accepts_minimal_supported_spec(map_spec_raw, write_yaml):
    issues = validate_file(write_yaml(map_spec_raw))
    assert [issue for issue in issues if issue.severity == "error"] == []


def test_validator_accepts_plane_outside_coverage_sets(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["geometry"] = {
        "wall": {
            "type": "plane",
            "corner": [0, 0, 0],
            "u_corner": [1, 0, 0],
            "v_corner": [0, 1, 0],
        }
    }
    issues = validate_file(write_yaml(payload))
    errors = [issue.message for issue in issues if issue.severity == "ERROR"]
    assert errors == []
    spec = load_map_spec(payload["map_id"], path=write_yaml(payload))
    assert any(item["targetname"] == "wall" for item in spec["geometry"])
    assert not any(item["targetname"] == "wall" for item in spec["seen"])
    assert not any(item["targetname"] == "wall" for item in spec["triggers"])


def test_validator_rejects_volume_seen_and_trigger(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["geometry"] = {
        "region": {
            "type": "volume",
            "corner": [0, 0, 0],
            "u_corner": [1, 0, 0],
            "v_corner": [0, 1, 0],
            "w_corner": [0, 0, 1],
        }
    }
    payload["seen"] = ["cube", "pedestal", "region"]
    payload["triggers"].append({"target": "region", "output": "OnStartTouch"})
    issues = validate_file(write_yaml(payload))
    errors = [issue.message for issue in issues if issue.severity == "ERROR"]
    assert any("must not be included in seen" in message for message in errors)
    assert any("must not define triggers" in message for message in errors)


def test_validator_rejects_reference_step_action(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["progress"][0]["reference_steps"][0]["action"] = "(teleport, cube)"
    issues = validate_file(write_yaml(payload))
    assert any(
        issue.severity == "ERROR" and "action labels are not supported" in issue.message
        for issue in issues
    )


def test_normalizer_rejects_reference_step_action(map_spec_raw):
    payload = copy.deepcopy(map_spec_raw)
    payload["progress"][0]["reference_steps"][0]["action"] = "(teleport, cube)"

    with pytest.raises(ValueError, match="unsupported action labels"):
        normalize_map_spec(payload, map_id="workshop/test_map")


def test_validator_recognizes_portal_laser_emitter_as_generic(
    map_spec_raw, write_yaml
):
    payload = copy.deepcopy(map_spec_raw)
    payload["entities"]["laser_emitter"] = {
        "targetname": "laser-emitter-1",
        "classname": "env_portal_laser",
    }

    issues = validate_file(write_yaml(payload))

    assert not [
        issue
        for issue in issues
        if issue.path == "entities.laser_emitter.classname"
        and "unknown classname" in issue.message
    ]


def test_validator_accepts_faith_plate_on_catapulted(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["entities"]["faith_plate"] = {
        "targetname": "catapult5-trigger",
        "classname": "trigger_catapult",
    }
    payload["seen"].append("faith_plate")
    payload["triggers"].append(
        {"target": "faith_plate", "output": "OnCatapulted"}
    )

    issues = validate_file(write_yaml(payload))

    assert not [issue for issue in issues if issue.severity == "ERROR"]
    assert not [
        issue
        for issue in issues
        if issue.path == "entities.faith_plate.classname"
        and "unknown classname" in issue.message
    ]


@pytest.mark.parametrize("classname", ["func_brush", "trigger_hurt"])
def test_validator_recognizes_generic_brush_entities(classname, map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["entities"]["brush_entity"] = {
        "targetname": "brush-entity-1",
        "classname": classname,
    }

    issues = validate_file(write_yaml(payload))

    assert not [
        issue
        for issue in issues
        if issue.path == "entities.brush_entity.classname"
        and "unknown classname" in issue.message
    ]


def test_validator_accepts_monster_box_is_on_button(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["entities"]["monster_box"] = {
        "targetname": "monster-box-1",
        "classname": "prop_monster_box",
    }
    payload["progress"][0]["predicate"] = "(monster_box, IsOnButton, pedestal)"

    issues = validate_file(write_yaml(payload))

    assert not [
        issue
        for issue in issues
        if issue.severity == "ERROR"
        and "IsOnButton" in issue.message
    ]


def test_validator_accepts_entity_inside_volume(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["geometry"] = {
        "cube_region": {
            "type": "volume",
            "corner": [0, 0, 0],
            "u_corner": [10, 0, 0],
            "v_corner": [0, 10, 0],
            "w_corner": [0, 0, 10],
        }
    }
    payload["progress"][0]["predicate"] = "(cube_region, EntityInside, cube)"

    issues = validate_file(write_yaml(payload))

    assert not [issue for issue in issues if issue.severity == "ERROR"]


def test_validator_reports_duplicate_yaml_key(tmp_path):
    path = tmp_path / "duplicate.yaml"
    path.write_text(
        "schema_version: 1\nmap_id: workshop/test_map\nmap_id: workshop/other\n",
        encoding="utf-8",
    )
    issues = validate_file(path)
    assert any("duplicate key" in issue.message for issue in issues)


def test_validator_reports_bad_progress_order(map_spec_raw, write_yaml):
    payload = copy.deepcopy(map_spec_raw)
    payload["progress"][1]["index"] = 4
    issues = validate_file(write_yaml(payload))
    assert any(
        issue.severity == "ERROR"
        and issue.path == "progress[1].index"
        and "must be 2" in issue.message
        for issue in issues
    )


def test_seen_visibility_bbox_names_use_clean_seen_ids():
    label_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "lib" / "label.nut"
    ).read_text(encoding="utf-8")
    function_body = label_script.split(
        "::PBench.Label.SeenVisibilityBboxName <- function", 1
    )[1].split("};", 1)[0]

    assert 'local name = base;' in function_body
    assert 'name = base + "_" + count;' in function_body
    assert '"pbench_" + base' not in function_body
    assert '"_vis"' not in function_body


def test_plane_visibility_debug_uses_registered_orientation():
    label_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "lib" / "label.nut"
    ).read_text(encoding="utf-8")
    function_body = label_script.split(
        "::PBench.Label.DebugPlane <- function", 1
    )[1].split("};", 1)[0]

    assert "::PBench.Label.DebugOrientedBox(" in function_body
    assert "plane.origin" in function_body
    assert "plane.size" in function_body
    assert "plane.angles" in function_body
    assert "PointsAabb" not in function_body


def test_portal_placement_listener_precedes_portal_entity_discovery():
    portal_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "device" / "portal.nut"
    ).read_text(encoding="utf-8")
    function_body = portal_script.split(
        "::PBench.Portal.Output.OnPlaced <- function", 1
    )[1].split("::PBench.Portal.Output.Setup <- function", 1)[0]

    setup_body = portal_script.split(
        "::PBench.Portal.Output.Setup <- function", 1
    )[1].split("::PBench.Portal.Output.SetupFizzlers", 1)[0]

    assert 'typeof color != "integer"' in function_body
    assert "::PBench.Portal.BuildPortalState(portal)" in function_body
    assert "::PBench.Portal.State.by_color.rawset(color, portalInfo)" in function_body
    assert '"OnPrimaryPortalPlaced"' in setup_body
    assert '"OnSecondaryPortalPlaced"' in setup_body
    assert "PBenchPortalPlacementTracked" in setup_body
    assert "ppmod.onportal(function" not in setup_body


def test_has_portal_on_has_no_unused_tolerance_parameter():
    plane_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "device" / "plane.nut"
    ).read_text(encoding="utf-8")
    signature = plane_script.split(
        "::PBench.Plane.HasPortalOn <- function", 1
    )[1].split("{", 1)[0]

    assert signature.strip() == "(id)"


def test_map_cache_is_bound_before_ready_and_shared_with_seen():
    root = Path(__file__).parents[2] / "vscripts" / "pbench"
    loader_script = (root / "map" / "loader.nut").read_text(encoding="utf-8")
    seen_script = (root / "task" / "seen.nut").read_text(encoding="utf-8")
    registry_script = (root / "map" / "entity_registry.nut").read_text(encoding="utf-8")
    finish_body = loader_script.split(
        "::PBench.MapLoader.FinishSpec <- function", 1
    )[1].split("::PBench.MapLoader.RegisterProgressSpec <- function", 1)[0]
    resolve_body = seen_script.split(
        "::PBench.Seen.ResolveEntity <- function", 1
    )[1].split("::PBench.Seen.BoolJson <- function", 1)[0]
    assert "::PBench.MapEntity.BindAll()" in finish_body
    assert finish_body.index("BindAll") < finish_body.index("SpecRegistered = true")
    assert "::PBench.MapEntity.Resolve(spec.targetname)" in resolve_body
    assert "next_resolve_at" not in seen_script
    # Entity identity resolution must use the shared cache. Hazard geometry
    # may separately enumerate same-name members to build a merged bbox.
    assert "FindByName" not in resolve_body
    assert "FindByClassname" not in resolve_body
    assert "::PBench.MapEntity.GetRecord(spec.targetname)" in seen_script
    assert "ResolveRetryInterval <- 0.5" in registry_script
    assert "::Entities.FindByName" in registry_script
    assert "::Entities.FindByClassname" in registry_script
    assert 'record.resolve_status = "targetname"' in registry_script
    assert 'record.resolve_status = "unique_classname"' in registry_script
    assert "::PBench.MapEntity.Records = {}" in registry_script
    assert "::PBench.MapEntity.Generation += 1" in registry_script
    assert '"entity_index" in entitySpec ? entitySpec.entity_index : null' in loader_script


def test_bootstrap_preserves_elevator_spawn_before_waiting_for_player_view():
    bootstrap_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "bootstrap.nut"
    ).read_text(encoding="utf-8")
    finish_body = bootstrap_script.split(
        "::PBench.Bootstrap.FinishInit <- function", 1
    )[1].split("::PBench.Bootstrap.Init <- function", 1)[0]
    assert "TeleportPlayerPastPreEntranceDoor" not in finish_body
    assert "SetAbsOrigin" not in finish_body
    assert "StartRuntimeWhenPlayerViewReady" in finish_body


def test_map_loader_opens_entrance_once_when_player_is_near():
    loader_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "map" / "loader.nut"
    ).read_text(encoding="utf-8")
    entrance_body = loader_script.split(
        "::PBench.MapLoader.OpenEntranceDoorWhenPlayerNear <- function", 1
    )[1].split(
        "::PBench.MapLoader.StartRuntimeWhenPlayerViewReady <- function", 1
    )[0]
    tick_body = loader_script.split(
        "::PBench.MapLoader.Tick <- function", 1
    )[1].split('printl("PBench map_loader loaded.")', 1)[0]

    assert "EntranceDoorTriggerDistance <- 128.0" in loader_script
    assert "if (::PBench.MapLoader.EntranceDoorOpenRequested)" in entrance_body
    assert 'Entities.FindByName(null, "@entrance_door")' in entrance_body
    assert "offset.Dot(offset) > triggerDistance * triggerDistance" in entrance_body
    assert 'EntFire("@entrance_door_open_rl", "Trigger", "", 0.0, playerEnt)' in entrance_body
    assert entrance_body.index("EntranceDoorOpenRequested = true") < entrance_body.index(
        'EntFire("@entrance_door_open_rl"'
    )
    assert "::PBench.MapLoader.OpenEntranceDoorWhenPlayerNear()" in tick_body
    assert "::PBench.MapLoader.EntranceDoorOpenRequested = false" in loader_script


def test_seen_normalization_preserves_yaml_alias_as_runtime_id(map_spec_raw):
    spec = normalize_map_spec(map_spec_raw, map_id="workshop/test_map")

    assert spec["seen"][0]["id"] == "cube"
    assert spec["seen"][0]["targetname"] == "cube-1"


def test_seen_tick_reuses_view_and_tracked_portal_contexts():
    seen_script = (
        Path(__file__).parents[2] / "vscripts" / "pbench" / "task" / "seen.nut"
    ).read_text(encoding="utf-8")
    tick_body = seen_script.split(
        "::PBench.Seen.Tick <- function", 1
    )[1].split("printl(\"PBench seen loaded.\")", 1)[0]

    assert tick_body.count("BuildVisibilityContext()") == 1
    assert tick_body.count("BuildTrackedPortalContext()") == 1
    assert "::PBench.Seen.SpecVisibility(" in tick_body
    assert "::PBench.Entity.IsEntityVisibleToPlayer(ent)" not in tick_body
    assert "::PBench.Seen.AllowPortalVisibility <- false" in seen_script
    assert "::PBench.Seen.AllowPortalVisibility\n" in tick_body
    assert "::PBench.SurfaceVisibility.IsVisible(" in seen_script


def test_visibility_finishes_direct_phase_before_tracked_portal_phase():
    visibility_script = (
        Path(__file__).parents[2]
        / "vscripts"
        / "pbench"
        / "lib"
        / "visibility.nut"
    ).read_text(encoding="utf-8")
    points_body = visibility_script.split(
        "::PBench.Entity.ArePointsVisibleWithContext <- function", 1
    )[1].split("::PBench.Entity.IsEntityVisibleWithContext <- function", 1)[0]
    portal_context_body = visibility_script.split(
        "::PBench.Entity.GetTrackedPortalEntity <- function", 1
    )[1].split(
        "::PBench.Entity.IsPointVisibleThroughPortalWithContext <- function", 1
    )[0]

    assert points_body.count("TransparentTraceClear(") == 1
    assert points_body.index("TransparentTraceClear(") < points_body.index(
        "IsPointVisibleThroughPortalWithContext("
    )
    assert "IsPointVisibleToPlayer(" not in points_body
    assert "State.by_color" in portal_context_body
    assert "Entities.FindByClassname" not in portal_context_body
