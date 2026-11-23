"""The built-in ``random`` model policy: a network-free stand-in decision call.

Server bring-up runs need the full decision pipeline exercised -- prompt and
image assembly, decision validation, the memory channel, the model-call fuse,
decisions.jsonl, offline aggregation -- without spending model budget. The
``agent_model.random`` policy receives exactly what ``call_llm`` receives and
returns exactly what the decision parser expects: a heuristic picks targets
from the semantic info, a configured share of decisions is random moves, and
the same ``model_request``/``model_response`` trace events keep budget
accounting and usage aggregation working. Token counts are estimated from
payload sizes and are for pipeline shape only; simulated latency is available
via ``latency_seconds`` but off by default (bring-up runs finish at full
speed).
"""

from __future__ import annotations

import json
import math
import random
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pbench.harnesses.common.trace import emit_model_trace
from pbench.profile import profile_section

# A model name with this prefix selects the random policy on its own, so a
# a ``random`` model preset cannot turn into a real API
# call by mistake.
RANDOM_MODEL_NAME_PREFIX = "random"
DEFAULT_RANDOM_MODEL_NAME = "random"

DEFAULT_RANDOM_RATIO = 0.3
# No simulated latency by default: bring-up runs finish at full speed. Set
# latency_seconds (e.g. [0.2, 1.5]) only when a run's pacing should mimic
# real model-call time.
DEFAULT_LATENCY_SECONDS = (0.0, 0.0)
# The notebook update interval: one memory.text every N decisions.
MEMORY_UPDATE_INTERVAL = 5
# Per-round declared wait/hold seconds stay well under the profile's
# round cap (15s) even when a random program stacks several timed actions.
_MAX_TIMED_SECONDS_PER_ROUND = 6.0

# Reactions per public semantic class (pbench.control.perception.protocol),
# scan order = priority. Unlisted classes fall through to the portal shot,
# which is legal against almost any visible surface.
_REACTIONS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"pedestal_button"}), "press_button"),
    (frozenset({"weighted_cube", "franken_cube", "reflection_cube",
                "sphere_cube", "turret"}), "pick_up"),
    (frozenset({"exit_door", "test_chamber_door", "entrance_door",
                "cube_button", "floor_button", "sphere_button",
                "faith_plate", "active_blue_portal", "active_orange_portal"}),
     "walk"),
)
_DEFAULT_REACTION = "portal"

_ALLOWED_SETTINGS_KEYS = frozenset(
    {"seed", "random_ratio", "latency_seconds", "doors_headstart"})

# Door classes in crossing priority: the spawn-side airlock/pre-door first,
# then the chamber entrance, then any later test-chamber/exit door.
_DOOR_CLASSES: tuple[str, ...] = (
    "pre_entrance_door", "entrance_door", "test_chamber_door", "exit_door",
)


@dataclass(frozen=True)
class RandomPolicySettings:
    """Parsed ``agent_model.random`` tunables."""

    seed: int | None = None
    random_ratio: float = DEFAULT_RANDOM_RATIO
    latency_seconds: tuple[float, float] = DEFAULT_LATENCY_SECONDS
    doors_headstart: int = 0


def _as_latency_seconds(value: Any) -> tuple[float, float]:
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(type(item) not in (int, float) or item < 0 for item in value)
            or value[0] > value[1]):
        raise ValueError(
            "agent_model.random.latency_seconds must be a [min, max] pair of "
            "non-negative numbers with min <= max")
    return (float(value[0]), float(value[1]))


def parse_random_settings(model: Mapping[str, Any]) -> RandomPolicySettings | None:
    """Resolve the random policy from the model settings mapping; None when off.

    Enabled by ``random: true`` (or a tunables mapping), or by a model name
    with the ``random`` prefix. Malformed values raise so a suite's config
    preflight reports them before any game boots.
    """
    value = model.get("random")
    name = str(model.get("name") or "")
    if value is None or value is False:
        if not name.startswith(RANDOM_MODEL_NAME_PREFIX):
            return None
        value = {}
    if value is True:
        value = {}
    if not isinstance(value, Mapping):
        raise ValueError(
            "agent_model.random must be true/false or a mapping with "
            f"{sorted(_ALLOWED_SETTINGS_KEYS)}")
    unknown = set(value) - _ALLOWED_SETTINGS_KEYS
    if unknown:
        raise ValueError(
            f"unknown key(s) in agent_model.random: {sorted(unknown)}; "
            f"allowed: {sorted(_ALLOWED_SETTINGS_KEYS)}")
    seed = value.get("seed")
    if seed is not None and (type(seed) is not int or isinstance(seed, bool)):
        raise ValueError("agent_model.random.seed must be an integer or null")
    random_ratio = value.get("random_ratio", DEFAULT_RANDOM_RATIO)
    if (type(random_ratio) not in (int, float) or isinstance(random_ratio, bool)
            or not 0.0 <= random_ratio <= 1.0):
        raise ValueError(
            "agent_model.random.random_ratio must be a fraction in [0, 1]")
    latency = _as_latency_seconds(
        value.get("latency_seconds", DEFAULT_LATENCY_SECONDS))
    doors_headstart = value.get("doors_headstart", 0)
    if (type(doors_headstart) is not int or isinstance(doors_headstart, bool)
            or doors_headstart < 0):
        raise ValueError(
            "agent_model.random.doors_headstart must be a non-negative integer")
    return RandomPolicySettings(
        seed=seed,
        random_ratio=float(random_ratio),
        latency_seconds=latency,
        doors_headstart=doors_headstart,
    )


class RandomHeuristicLlm:
    """The drop-in ``llm_callable``: heuristic + random decisions, no network.

    One call parses the user-message payload (the same JSON the real model
    reads), picks a short action program, and answers in the decision-schema
    shape. Trace events mirror ``call_llm`` field-for-field so the
    ``max_model_calls`` fuse, ``model_api_seconds``, and usage aggregation
    behave exactly as on a real run.
    """

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_RANDOM_MODEL_NAME,
        max_actions: int = 5,
        grounded_control: bool = False,
        memory_enabled: bool = False,
        seed: int | None = None,
        random_ratio: float = DEFAULT_RANDOM_RATIO,
        latency_seconds: tuple[float, float] = DEFAULT_LATENCY_SECONDS,
        doors_headstart: int = 0,
    ):
        self.grounded_control = bool(grounded_control)
        self.model_name = str(model_name)
        self.max_actions = max(1, int(max_actions))
        self.memory_enabled = bool(memory_enabled)
        self.random_ratio = float(random_ratio)
        self.latency_seconds = (float(latency_seconds[0]),
                                float(latency_seconds[1]))
        self.doors_headstart = max(0, int(doors_headstart))
        self._rng = random.Random(seed)
        self._decision_count = 0
        self._next_portal_color = "blue"

    # ------------------------------------------------------------- call boundary

    def __call__(self, **kwargs) -> dict[str, Any]:
        system_prompt = str(kwargs.get("system_prompt") or "")
        user_prompt = str(kwargs.get("user_prompt") or "")
        model_name = str(kwargs.get("model_name") or self.model_name)
        refs = kwargs.get("user_image_refs")
        payload = self._parse_payload(user_prompt)

        call_id = uuid.uuid4().hex
        request = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [
                    {"type": "text", "text": user_prompt},
                    *([{"type": "image_file", "frame": dict(ref)}
                       for ref in refs] if refs is not None else []),
                ]},
            ],
            "response_format": {"type": "json_object"},
            "random": True,
        }
        emit_model_trace({"type": "model_request", "call_id": call_id,
                          "attempt": 1, "request": request})
        started = time.monotonic()
        if self.latency_seconds[1] > 0:
            time.sleep(self._rng.uniform(*self.latency_seconds))
        decision = self._decide(payload)
        if 'notes' in (kwargs.get('output_schema') or {}).get('properties', {}):
            decision['notes'] = decision.pop('reasoning')
        raw_text = json.dumps(decision, ensure_ascii=False)
        emit_model_trace({
            "type": "model_response", "call_id": call_id, "attempt": 1,
            "api_seconds": time.monotonic() - started,
            "raw_text": raw_text, "model": model_name,
            "finish_reason": "stop",
            "usage": self._synthetic_usage(
                system_prompt, user_prompt, len(refs or ()), raw_text),
        })
        return decision

    # --------------------------------------------------------------- policy

    def _decide(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._decision_count += 1
        ext = self._exteroception(payload)
        objects = self._annotated_objects(ext)
        if self.doors_headstart and self._decision_count <= self.doors_headstart:
            actions, note = self._door_program(objects)
        elif self._worst_last_status(payload) in ("rejected", "error"):
            actions, note = self._recovery_program()
        elif self._rng.random() < self.random_ratio:
            actions, note = self._random_program(ext, objects)
        else:
            actions, note = self._heuristic_program(ext, objects)
        decision = {
            "observation": self._observation_text(payload, objects),
            "reasoning": f"[random] {note}",
            "actions": actions[:self.max_actions],
        }
        if (self.memory_enabled
                and self._decision_count % MEMORY_UPDATE_INTERVAL == 0):
            decision["memory"] = {
                "text": (f"step {payload.get('env_step')}: {note}")[:200],
            }
        return decision

    def _door_program(
        self, objects: list[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        doors = [item for item in objects
                 if str(item.get("semantic_class") or "") in _DOOR_CLASSES
                 and type(item.get("obj_frame_id")) is int and bool(item["obj_frame_id"])]
        if not doors:
            return ([self._turn_action(self._rng.uniform(45, 120))],
                    "door headstart: no annotated door in view; turning to "
                    "search for one")
        doors.sort(key=lambda item: (
            _DOOR_CLASSES.index(str(item.get("semantic_class"))),
            -self._bbox_area(item.get("bbox_2d"))))
        target = doors[0]
        obj_frame_id = target.get("obj_frame_id")
        return ([{"name": "traverse_door",
                  "arguments": {"obj_frame_id": obj_frame_id}}],
                f"door headstart: crossing visible "
                f"{target.get('semantic_class')} (ID {obj_frame_id})")

    @staticmethod
    def _bbox_area(bbox: Any) -> float:
        try:
            x0, y0, x1, y1 = bbox
            return max(0.0, float(x1) - float(x0)) * max(0.0, float(y1) - float(y0))
        except (TypeError, ValueError):
            return 0.0

    def _recovery_program(self) -> tuple[list[dict[str, Any]], str]:
        rng = self._rng
        actions = [self._turn_action(rng.uniform(45, 120))]
        if rng.random() < 0.5:
            actions.append({"name": rng.choice(["look_up", "look_down"]),
                            "arguments": {}})
        return actions, ("last round reported a failure; changing viewpoint "
                         "before retrying")

    def _heuristic_program(
        self, ext: Mapping[str, Any], objects: list[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        rng = self._rng
        target = self._select_target(objects)
        if target is None:
            actions = [self._turn_action(rng.uniform(60, 150))]
            note = "nothing annotated in view; searching for targets"
            if rng.random() < 0.5:
                actions.append({"name": rng.choice(["look_up", "look_down"]),
                                "arguments": {}})
            return actions, note

        cls = str(target.get("semantic_class") or "unknown")
        obj_frame_id = target.get("obj_frame_id")
        center = self._bbox_center(target.get("bbox_2d"))
        reaction = self._reaction_for(cls)
        if reaction == "press_button":
            return ([self._aim_action(center), {"name": "press_button", "arguments": {}}],
                    f"button ({cls}, ID {obj_frame_id}) centered in view; pressing it")
        if reaction == "pick_up":
            return ([self._aim_action(center), {"name": "pick_up", "arguments": {}}],
                    f"portable object ({cls}, ID {obj_frame_id}) in reach; grabbing it")
        if reaction == "walk" and not self.grounded_control:
            return ([self._aim_action(center), self._hold_action()],
                    f"walk target ({cls}, ID {obj_frame_id}) ahead; exploring toward it")
        if reaction == "walk":
            return ([{"name": "move_to_image_point", "arguments": {"image_xy": center}}],
                    f"walk target ({cls}, ID {obj_frame_id}) ahead; moving toward it")
        color = self._next_portal_color
        self._next_portal_color = ("orange" if color == "blue" else "blue")
        aim = ({"name": "aim_at_entity", "arguments": {"obj_frame_id": obj_frame_id}}
               if self.grounded_control and bool(obj_frame_id) and rng.random() < 0.2 else self._aim_action(center))
        return ([aim, {"name": "fire_portal",
                       "arguments": {"portal_color": color}}],
                f"portalable surface ({cls}, ID {obj_frame_id}) in view; "
                f"placing the {color} portal")

    def _random_program(
        self, ext: Mapping[str, Any], objects: list[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        rng = self._rng
        walk = self._random_floor_point()
        floor_point = walk[0]
        timed_seconds = 0.0
        actions: list[dict[str, Any]] = []
        for _ in range(rng.randint(1, min(3, self.max_actions))):
            builders = [
                lambda: self._turn_action(rng.uniform(15, 120)),
                lambda: {"name": rng.choice(["look_up", "look_down"]),
                         "arguments": {}},
                lambda: {"name": "level_view", "arguments": {}},
                lambda: {"name": "jump", "arguments": {}},
            ]
            if self.grounded_control:
                builders.append(lambda: {"name": "move_to_image_point", "arguments": {"image_xy": floor_point}})
            if timed_seconds + 1.5 <= _MAX_TIMED_SECONDS_PER_ROUND:
                builders.append(lambda: {"name": "wait", "arguments": {
                    "seconds": round(rng.uniform(0.3, 1.5), 1)}})
            if timed_seconds + 2.5 <= _MAX_TIMED_SECONDS_PER_ROUND:
                builders.append(lambda: self._hold_action())
            if self.grounded_control and objects:
                candidates = [item.get("obj_frame_id")
                              for item in objects if type(item.get("obj_frame_id")) is int and bool(item["obj_frame_id"])]
                if candidates:
                    builders.append(lambda: {"name": "aim_at_entity", "arguments": {
                        "obj_frame_id": rng.choice(candidates)}})
            action = rng.choice(builders)()
            timed_seconds += self._declared_seconds(action)
            actions.append(action)
        return actions, "exploration round: randomized movement to vary the state"

    # -------------------------------------------------------------- payloads

    @staticmethod
    def _parse_payload(user_prompt: str) -> dict[str, Any]:
        try:
            payload = json.loads(user_prompt)
        except (json.JSONDecodeError, TypeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _exteroception(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        info = payload.get("perception")
        if not isinstance(info, Mapping):
            return {}
        ext = info.get("exteroception")
        return ext if isinstance(ext, Mapping) else {}

    @staticmethod
    def _annotated_objects(ext: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        objects = []
        for item in ext.get("objects") or ():
            if not isinstance(item, Mapping):
                continue
            bbox = item.get("bbox_2d")
            if (isinstance(bbox, (list, tuple)) and len(bbox) == 4
                    and all(isinstance(v, (int, float)) and 0.0 <= v <= 1.0
                            for v in bbox)):
                objects.append(item)
        return objects

    @staticmethod
    def _worst_last_status(payload: Mapping[str, Any]) -> str | None:
        worst = None
        feedback = payload.get("action_feedback") or {}
        for entry in feedback.get("last_actions") or ():
            if not isinstance(entry, Mapping):
                continue
            outcome = entry.get("execution") or {}
            status = outcome.get("status") if isinstance(outcome, Mapping) else None
            if status == "error":
                return "error"
            if status == "rejected":
                worst = "rejected"
        return worst

    @staticmethod
    def _reaction_for(semantic_class: str) -> str:
        for classes, reaction in _REACTIONS:
            if semantic_class in classes:
                return reaction
        return _DEFAULT_REACTION

    @classmethod
    def _select_target(
        cls, objects: list[Mapping[str, Any]],
    ) -> Mapping[str, Any] | None:
        """Highest-priority, then largest box nearest the view center."""
        best = None
        best_key = None
        for item in objects:
            cls = str(item.get("semantic_class") or "unknown")
            rank = next((index for index, (classes, _) in enumerate(_REACTIONS)
                         if cls in classes), len(_REACTIONS))
            x1, y1, x2, y2 = item["bbox_2d"]
            center = ((x1 + x2) / 2, (y1 + y2) / 2)
            area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
            offset = ((center[0] - 0.5) ** 2 + (center[1] - 0.5) ** 2) ** 0.5
            key = (rank, -(area * (1.0 - min(offset, 1.0))))
            if best_key is None or key < best_key:
                best, best_key = item, key
        return best


    def _random_floor_point(self) -> tuple[list[float], float]:
        """A floor-biased image point for exploration."""
        return ([round(self._rng.uniform(0.2, 0.8), 3),
                 round(self._rng.uniform(0.6, 0.95), 3)], 0.0)

    # --------------------------------------------------------------- actions

    @staticmethod
    def _declared_seconds(action: Mapping[str, Any]) -> float:
        if action.get("name") in ("move_for_duration", "wait"):
            value = (action.get("arguments") or {}).get("seconds")
            return float(value) if isinstance(value, (int, float)) else 0.0
        return 0.0

    def _turn_action(self, degrees: float) -> dict[str, Any]:
        return {"name": "turn", "arguments": {
            "direction": self._rng.choice(["left", "right", "up", "down"]),
            "degrees": round(max(5.0, min(180.0, float(degrees))), 1),
        }}

    def _aim_action(self, image_xy: list[float]) -> dict[str, Any]:
        if not self.grounded_control:
            # Approximate the dominant image offset with one legal body turn.
            # This heuristic does not resolve a scene point or track it.
            cfg = profile_section("control")
            half_tan = math.tan(math.radians(cfg["image_horizontal_fov_deg"]) / 2)
            yaw = math.degrees(math.atan((image_xy[0] * 2 - 1) * half_tan))
            pitch = math.degrees(math.atan((image_xy[1] * 2 - 1) * half_tan
                                           / cfg["image_aspect_ratio"]))
            direction = (("right" if yaw >= 0 else "left") if abs(yaw) >= abs(pitch)
                         else ("down" if pitch >= 0 else "up"))
            return {"name": "turn", "arguments": {
                "direction": direction, "degrees": round(max(abs(yaw), abs(pitch)), 2)}}
        return {"name": "aim_at_image_point", "arguments": {
            "image_xy": [round(max(0.02, min(0.98, value)), 4)
                         for value in image_xy],
        }}

    def _hold_action(self) -> dict[str, Any]:
        keys = self._rng.choice((["w"], ["a"], ["s"], ["d"],
                                 ["w", "a"], ["w", "d"], ["s", "a"], ["s", "d"]))
        return {"name": "move_for_duration", "arguments": {
            "keys": list(keys), "seconds": round(self._rng.uniform(0.5, 2.5), 1),
        }}

    @staticmethod
    def _bbox_center(bbox) -> list[float]:
        x1, y1, x2, y2 = (float(value) for value in bbox)
        return [(x1 + x2) / 2, (y1 + y2) / 2]

    # ------------------------------------------------------------------ text

    @staticmethod
    def _observation_text(
        payload: Mapping[str, Any], objects: list[Mapping[str, Any]],
    ) -> str:
        remaining = payload.get("remaining_seconds")
        budget = (f"{float(remaining):.0f}s of budget left"
                  if isinstance(remaining, (int, float)) else "budget unknown")
        if not objects:
            return f"no annotated objects in view; {budget}"
        classes = ", ".join(sorted({
            str(item.get("semantic_class") or "unknown") for item in objects
        }))
        return (f"{len(objects)} annotated object(s) in view ({classes}); "
                f"{budget}")

    @staticmethod
    def _synthetic_usage(system_prompt: str, user_prompt: str,
                         image_count: int, raw_text: str) -> dict[str, int]:
        # Four characters per token is the usual order-of-magnitude estimate;
        # each attached frame carries a fixed overhead. Pipeline-shape only.
        prompt_tokens = (len(system_prompt) + len(user_prompt)) // 4 + 300 * image_count
        completion_tokens = max(1, len(raw_text) // 4)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
