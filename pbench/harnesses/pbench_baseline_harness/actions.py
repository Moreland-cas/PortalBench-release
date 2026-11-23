"""Default harness JSON response envelope over environment actions."""
from pbench.env.benchmark.actions import *

def decision_schema(*, max_actions=MAX_ACTIONS_PER_DECISION,
                    include_grounded=False, anti_distillation=False):
    """The model-facing decision schema over one action catalog.

    ``include_grounded`` admits the implemented composites of
    ``pbench.control.grounded_control`` next to the egocentric catalog; only
    the grounded-control run arm sets it.
    """
    annotation = "notes" if anti_distillation else "reasoning"
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object", "additionalProperties": False,
            "required": ["observation", annotation, "actions"],
            "properties": {
                "observation": {"type": "string"},
                annotation: {"type": ["string", "null"] if anti_distillation else "string"},
                "actions": action_list_schema(max_actions=max_actions,
                                              include_grounded=include_grounded),
                # The agent-authored notebook for the next decision. Detailed
                # frame-reference and budget checks are fail-soft and applied
                # by pbench.harnesses.pbench_baseline_harness.memory, not by this hard schema.
                "memory": {"type": ["object", "null"], "additionalProperties": False,
                           "properties": {
                               "text": {"type": "string"},
                               "images": {"type": "array", "items": {
                                   "type": "object", "additionalProperties": False,
                                   "required": ["life_id", "env_step"], "properties": {
                                       "life_id": {"type": "integer", "minimum": 0},
                                       "env_step": {"type": "integer", "minimum": 0},
                                       "note": {"type": ["string", "null"]},
                                   }}},
                           }},
            }}
