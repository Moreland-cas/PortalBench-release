import copy
import json

import pytest

from pbench.maps.core.map_spec import analysis_interaction_type, normalize_map_spec
from pbench.maps.core.validate_map_spec import validate_file


def annotation(**changes):
    return {"annotation_status": "reviewed", "mechanisms": ["property_transport", "surface_state"],
            "constraints": [], "dependency_chains": [
                {"chain": ["property_transport", "surface_state"],
                 "evidence": "Portals carry gel near {cube}; the coated surface is used to bounce."}],
            **changes}


@pytest.mark.parametrize("changes,match", [
    ({"rationale": "legacy"}, "unknown analysis"),
    ({"interaction_type": "dependent_composition"}, "unknown analysis"),
    ({"annotation_status": "auto_reviewed"}, "annotation_status"),
    ({"mechanisms": ["lifecycle_or_hazard"]}, "vocabulary"),
    ({"mechanisms": []}, "non-empty"),
    ({"mechanisms": ["surface_state", "surface_state"]}, "unique"),
    ({"constraints": ["momentum_transport"]}, "vocabulary"),
    ({"constraints": ["time_window", "time_window"]}, "unique"),
    ({"constraints": "time_window"}, "vocabulary"),
    ({"constraints": [dict(label="time_window")]}, "vocabulary"),
    ({"dependency_chains": None}, "must be a list"),
    ({"dependency_chains": ["property_transport"]}, "only chain and evidence"),
    ({"dependency_chains": [{"chain": ["property_transport", "surface_state"],
                             "evidence": "x", "effect": "legacy"}]}, "only chain and evidence"),
    ({"dependency_chains": [{"chain": ["surface_state"], "evidence": "x"}]}, "two different"),
    ({"dependency_chains": [{"chain": ["surface_state", "surface_state"], "evidence": "x"}]}, "two different"),
    ({"dependency_chains": [{"chain": ["made_up", "surface_state"], "evidence": "x"}]}, "two different"),
    ({"dependency_chains": [{"chain": [{}, "surface_state"], "evidence": "x"}]}, "two different"),
    ({"dependency_chains": [{"chain": ["property_transport", "momentum_transport"], "evidence": "x"}]}, "belong"),
    ({"dependency_chains": [{"chain": ["property_transport", "surface_state"], "evidence": "  "}]}, "non-empty text"),
    ({"dependency_chains": [{"chain": ["property_transport", "surface_state"], "evidence": 1}]}, "non-empty text"),
    ({"dependency_chains": [{"chain": ["property_transport", "surface_state"],
                             "evidence": "{ghost} is not an alias"}]}, "unknown alias"),
])
def test_loader_and_validator_share_analysis_validation(map_spec_raw, write_yaml, changes, match):
    map_spec_raw["analysis"] = annotation(**changes)
    with pytest.raises(ValueError, match=match):
        normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])
    issues = validate_file(write_yaml(map_spec_raw))
    assert any(i.severity == "ERROR" and "normalize_map_spec failed" in i.message for i in issues)


def test_drafts_preserve_unknown_fields_and_cannot_be_promoted_incomplete(map_spec_raw):
    assert analysis_interaction_type(None) is None
    for fields in ({}, {"mechanisms": ["portal_connectivity"]},
                   {"mechanisms": ["portal_connectivity"], "constraints": []}):
        map_spec_raw["analysis"] = fields
        draft = normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])["analysis"]
        assert draft == {"annotation_status": "unreviewed", **fields}
        assert analysis_interaction_type(draft) is None
        map_spec_raw["analysis"] = {**draft, "annotation_status": "reviewed"}
        with pytest.raises(ValueError, match="reviewed analysis requires"):
            normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])


def test_empty_chains_and_nonadjacent_repeated_mechanisms_are_valid(map_spec_raw):
    for chains, kind in (([], "independent_use"), ([{
            "chain": ["property_transport", "surface_state", "property_transport"],
            "evidence": "Routed gel enables a new portal surface used to route another flow."}],
            "dependent_composition")):
        map_spec_raw["analysis"] = annotation(dependency_chains=chains)
        normalized = normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])
        assert analysis_interaction_type(normalized["analysis"]) == kind
        assert normalized["analysis"] == map_spec_raw["analysis"]


@pytest.mark.parametrize("track", ["A", "B", "C", "C-Ego"])
def test_analysis_does_not_change_runtime_or_public_payload(map_spec_raw, track):
    from pbench.env.benchmark.boundary import AgentObservationBoundary
    from pbench.harnesses.pbench_baseline_harness.context import observation_payload
    from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
    from pbench.env.benchmark.observation import AgentObservation, ObservationConfig
    from tests.baselines.test_agent_protocol import _layout_segmentation
    import numpy as np

    map_spec_raw.update(plan="搬运 {cube}", plan_english="Carry {cube}")
    plain = normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])
    map_spec_raw["analysis"] = annotation()
    labeled = normalize_map_spec(map_spec_raw, map_id=map_spec_raw["map_id"])
    class Console:
        def __init__(self):
            self.commands = []

        def command(self, expression, **kwargs):
            self.commands.append(expression)
            return ""

    commands = []
    for spec in (plain, labeled):
        console = Console()
        BenchmarkLifecycle(None)._register_map_spec(console, spec, timeout=1, outputs=[])
        commands.append(console.commands)
    assert commands[0] == commands[1]
    layout, plan = track != "A", track in ("C", "C-Ego")
    config = ObservationConfig(perception=True, geometry_3d=True, layout_3d=layout,
                               solution_plan=plan, stable_object_ids=True)
    obs = AgentObservation(image=np.zeros((8, 12, 3), dtype=np.uint8), agent_step=0,
                           env_step=0, elapsed_seconds=0, remaining_seconds=300,
                           segmentation=_layout_segmentation())
    payloads = []
    for spec in (plain, labeled):
        boundary = AgentObservationBoundary(config, map_id=spec["map_id"], map_spec=spec)
        payloads.append(observation_payload(boundary.prepare(copy.deepcopy(obs))))
    assert payloads[0] == payloads[1]
    assert "dependency_chains" not in json.dumps(payloads[1])
