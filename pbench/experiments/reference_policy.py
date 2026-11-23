"""Small author-script runner over physical controls; no game startup here.

This is privileged control-stack validation, never a submitted agent track.
Authors supply map-specific world targets and execute only after game setup.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

from pbench.control.controller.game import GameController


ALLOWED = frozenset({"aim_at", "wait", "jump", "fire_portal", "tap_use", "navigate_to_world_target"})


def validate_steps(steps):
    if not isinstance(steps, list) or not steps:
        raise ValueError("reference policy needs a nonempty authored step list")
    for step in steps:
        if not isinstance(step, dict) or set(step) - {"method", "arguments", "public_correspondence", "note"}:
            raise ValueError("invalid reference step fields")
        method = step.get("method")
        if not isinstance(method, str) or method not in ALLOWED:
            raise ValueError(f"reference method is not a physical-control primitive: {method!r}")
        arguments = step.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ValueError("reference arguments must be a mapping")
        inspect.signature(getattr(GameController, method)).bind(None, **arguments)
        if not isinstance(step.get("public_correspondence"), str) or not step["public_correspondence"].strip():
            raise ValueError("each step must disclose correspondence to the public interface")
    return steps


def execute_reference_steps(controller, steps, trace_path: Path, *, observe):
    """Execute a validated, fixed script with real input and observable feedback.

    The caller owns session/game budgets and supplies the ordinary observation
    hook. Stop on an interface failure; success here never means puzzle solved.
    """
    validate_steps(steps)
    trace_path = Path(trace_path)
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("x", encoding="utf-8") as stream:
        for index, step in enumerate(steps):
            result = getattr(controller, step["method"])(**step.get("arguments", {}))
            feedback = observe()
            entry = {"step": index, "spec": step, "interface_success": result.ok,
                     "detail": result.reason, "observation": feedback,
                     "puzzle_success": "read_engine_completion_record"}
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            stream.flush()
            if not result.ok:
                return False
    return True
