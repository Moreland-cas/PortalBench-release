"""Strict track/harness/model composition, independent of machine resources."""
from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import secrets

import yaml

from pbench.experiments.batch_config import CONFIGS_DIR, load_batch_snapshot

MODEL_PRESETS = {
    "sol": "close_weights/openai_6_1_sol_xhigh", "opus": "close_weights/anthropic_opus_5_5_xhigh",
    "argon": "close_weights/google_gemini_4_argon_medium", "qwen": "backup/qwen3_8_27b_xhigh", "qwen_max": "backup/qwen3_8_max_0902_low",
    "glm": "backup/glm_5_3_flash_high", "deepseek": "open_weights/deepseek_v4_1_flash_1017_high", "kimi": "open_weights/kimi_k3_1_pro_high",
    "astra": "backup/openai_6_astra_xhigh", "luna": "close_weights/openai_6_luna_xhigh",
    "minimax": "open_weights/minimax_m3_1_flash_xhigh",
}


def load_component(kind: str, name: str) -> tuple[dict, dict]:
    path = Path(name).expanduser()
    if not path.is_file():
        path = CONFIGS_DIR / kind / (name if name.endswith(".yaml") else name + ".yaml")
    if kind == "models" and not path.is_file() and Path(name).name == name:
        # Preserve unqualified CLI names after organizing model configs.
        filename = name if name.endswith(".yaml") else name + ".yaml"
        candidates = [p for group in ("open_weights", "close_weights", "backup")
                      if (p := CONFIGS_DIR / kind / group / filename).is_file()]
        if len(candidates) > 1:
            raise ValueError(f"ambiguous model config {name}; specify its folder")
        if candidates:
            path = candidates[0]
    path = path.resolve()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{kind} config must be a mapping: {path}")
    reference = (path.relative_to(CONFIGS_DIR.resolve()).as_posix()
                 if path.is_relative_to(CONFIGS_DIR.resolve()) else f"{kind}/{path.name}")
    return data, {"name": path.name, "path": reference}


def compose(track: str, harness: str, model: str) -> tuple[dict, dict, dict]:
    components = [load_component(kind, name) for kind, name in
                  (("tracks", track), ("harnesses", harness), ("models", model))]
    t, h, m = [copy.deepcopy(data) for data, _ in components]
    allowed = [
        {"agent_input", "agent_output", "environment", "run", "budget", "initial_prompt"},
        {"agent", "memory", "supervisor", "run"},
        {"agent_model"},
    ]
    for data, keys, label in zip((t, h, m), allowed, ("track", "harness", "model")):
        if extra := data.keys() - keys:
            raise ValueError(f"unknown {label} keys: {sorted(extra)}")
    if "memory" in t.get("agent_input", {}):
        raise ValueError("memory belongs to the harness, not the track")
    if set(t.get("run", {})) - {"count_agent_time"}:
        raise ValueError("track.run only accepts count_agent_time; budgets belong in budget")
    if set(h.get("run", {})) - {"verbose"}:
        raise ValueError("harness.run only accepts verbose; experiment budgets belong to the track")
    budget = t.pop("budget", None)
    if not isinstance(budget, dict) or set(budget) not in (
        {"game_time_seconds", "max_interactions"},
        {"game_time_seconds", "max_model_calls"},  # archived call-budget tracks
    ):
        raise ValueError("track budget requires game_time_seconds and max_interactions (legacy: max_model_calls)")
    for key, value in budget.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"budget.{key} must be finite and positive")
    budget_key = "max_interactions" if "max_interactions" in budget else "max_model_calls"
    if not isinstance(budget[budget_key], int):
        raise ValueError(f"{budget_key} must be an integer")
    if not isinstance(m.get("agent_model"), dict) or not m["agent_model"].get("name"):
        raise ValueError("model config requires agent_model.name")
    if m["agent_model"].get("api_key"):
        raise ValueError("API keys must come from the environment, not model YAML")
    from pbench.harnesses.common.model_settings import resolve_model_settings
    m["agent_model"] = resolve_model_settings(m["agent_model"])
    h.setdefault("agent", {}).setdefault("settings", {})["memory_budget"] = h.pop("memory", {"enabled": False})
    agent = h.setdefault("agent", {})
    if "goal" in agent:
        raise ValueError("initial task prompt belongs to track.initial_prompt")
    if "config" in agent or "model" in agent.get("settings", {}):
        raise ValueError("composed harnesses must inline settings and use a separate model YAML")
    t.setdefault("run", {}).update(h.pop("run", {}))
    t.update(h)
    t.update(m)
    if "initial_prompt" in t:
        prompt = t.pop("initial_prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("track.initial_prompt must be a nonempty string")
        t["agent"]["goal"] = prompt
    # The adapter preserves the existing baseline config schema. Memory is
    # authored exclusively by the harness above, not by environment tracks.
    load_batch_snapshot(yaml.safe_dump(t))
    sources = {kind: identity for kind, (_, identity) in
               zip(("track", "harness", "model"), components)}
    return t, budget, sources


def resolve_difficulty_map_list(difficulty: str) -> Path:
    """Resolve a difficulty alias to its current versioned map list."""
    registry_path = CONFIGS_DIR / "map_sets" / "difficulties.yaml"
    try:
        registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid difficulty registry: {registry_path}") from exc
    if not isinstance(registry, dict) or difficulty not in registry:
        raise ValueError(f"unknown difficulty {difficulty!r} in {registry_path}")
    filename = registry[difficulty]
    if filename is None:
        raise ValueError(f"--difficulty {difficulty} is not available yet; add its frozen map list "
                         f"and register it in {registry_path}")
    if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".yaml"):
        raise ValueError(f"difficulty {difficulty!r} must reference a YAML filename under {registry_path.parent}")
    path = registry_path.parent / filename
    if not path.is_file():
        raise ValueError(f"map list for --difficulty {difficulty} does not exist: {path}")
    return path.resolve()


def select_maps(specs_dir: Path, *, n: int | None, seed: int | None,
                map_list: Path | None = None) -> tuple[list[Path], dict]:
    candidates = sorted(specs_dir.glob("*.yaml"), key=lambda p: p.name)
    if map_list:
        names = yaml.safe_load(map_list.read_text(encoding="utf-8"))
        if not isinstance(names, list) or not names or not all(isinstance(x, str) for x in names):
            raise ValueError("--appoint-map-list must contain a nonempty YAML list of map filenames")
        maps = []
        for name in names:
            if Path(name).name != name or not name.endswith(".yaml"):
                raise ValueError("map-list entries must be filenames under the map specs directory")
            path = specs_dir / name
            if not path.is_file():
                raise ValueError(f"unknown map: {name}")
            maps.append(path)
        if len(set(names)) != len(names):
            raise ValueError("map-list contains duplicate maps")
        selection = {"mode": "list"}
    elif n is None:
        if not candidates:
            raise ValueError("no map specs found")
        maps = candidates
        selection = {"mode": "all"}
    else:
        if n < 1 or n > len(candidates):
            raise ValueError(f"map count must be between 1 and {len(candidates)}")
        seed = secrets.randbits(63) if seed is None else seed
        maps = random.Random(seed).sample(candidates, n)
        selection = {"mode": "backup/random", "seed": seed}
    return maps, dict(selection, n=len(maps))
