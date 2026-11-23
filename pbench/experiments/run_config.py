"""Typed loading for environment, agent, and run configuration.

Experiment YAML sections — each answers one question:

- ``runtime_config``  — where the game runs (machine layer, another YAML).
- ``environment``     — which map, and how the session boots/lives.
- ``agent``           — who plays: implementation selector and explicit settings.
- ``agent_input``     — everything the model receives each decision: prompt
                        modules, perception channels, notebook budget.
- ``agent_output``    — the action side of the protocol: catalog + envelope.
- ``agent_model``     — the model backend: endpoint, sampling, retries, or
                        the built-in ``random`` policy (no network).
- ``supervisor``      — human/debug-only visualization (never model-facing).
- ``run``             — budgets and IO only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import math
from pathlib import Path
from typing import Any, Mapping

import yaml

from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.env.benchmark.task import DEFAULT_GOAL
from pbench.harnesses.registry import configure_harness
from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.observation import (
    DEFAULT_OBS_IMAGE_SIZE,
    ObservationConfig,
)

# Experiment-facing name; implementation lives with the environment adapter.
EnvironmentConfig = PortalBenchEnvConfig


@dataclass(frozen=True)
class RunLoopConfig:
    time_limit_seconds: float = 300.0
    count_agent_time: bool = False
    output_dir: Path = Path("data/run_data/vlm")
    output_layout: str = "unique"
    verbose: bool = False
    max_decisions: int = 1000
    # Fed from the agent_output section: upper bound on one decision's action
    # list; also stated in the agent system prompt and enforced where
    # decisions are parsed.
    max_actions_per_decision: int = 5
    # Fed from the agent_output section: admit the composite catalog of
    # pbench.control.grounded_control to model decisions (protocol v79+).
    grounded_control: bool = False
    # Cap on complete model returns, including empty/malformed output.
    # Transport failures do not count. None leaves max_decisions/time as bounds.
    max_model_calls: int | None = None
    max_interactions: int | None = 300
    run_id: str | None = None

    def __post_init__(self):
        if self.run_id is not None and (not isinstance(self.run_id, str) or not self.run_id.strip()):
            raise ValueError("run.run_id must be a nonempty string or null")
        if self.output_layout not in {"unique", "direct"}:
            raise ValueError("run.output_layout must be unique or direct")
        if type(self.max_decisions) is not int or self.max_decisions <= 0:
            raise ValueError("run.max_decisions must be a positive integer")
        if (type(self.max_actions_per_decision) is not int
                or self.max_actions_per_decision <= 0):
            raise ValueError(
                "agent_output.max_actions_per_decision must be a positive integer")
        if self.max_interactions is not None and (type(self.max_interactions) is not int or self.max_interactions <= 0):
            raise ValueError("run.max_interactions must be a positive integer or null")
        if (self.max_model_calls is not None
                and (type(self.max_model_calls) is not int
                     or self.max_model_calls <= 0)):
            raise ValueError("run.max_model_calls must be a positive integer or null")


@dataclass(frozen=True)
class ExperimentConfig:
    runtime_config: Path
    environment: PortalBenchEnvConfig
    agent: AgentConfig
    run: RunLoopConfig

    def __post_init__(self):
        # YAML loading, programmatic construction and dataclasses.replace all
        # resolve agent-facing policy through the same authoritative builder.
        object.__setattr__(self, "agent", build_agent_config(self))


def build_agent_config(config: ExperimentConfig) -> AgentConfig:
    """Derive the agent policy and budgets from the experiment's typed fields."""
    observation = config.environment.observation
    settings = dict(config.agent.settings)
    agent = replace(config.agent, settings={
        **settings,
        "observation_policy": asdict(observation),
        "grounded_control": config.run.grounded_control,
        "max_actions_per_decision": config.run.max_actions_per_decision,
        "time_limit_seconds": config.run.time_limit_seconds,
        "max_model_calls": config.run.max_model_calls,
        "max_interactions": config.run.max_interactions,
        "count_agent_time": config.run.count_agent_time,
    })
    return configure_harness(agent, observation=observation)


def _mapping(value: Any, context: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{context} must be a mapping")
    return dict(value)


def _resolve_path(value: Any, *, base: Path, context: str) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError(f"{context} is required")
    path = Path(value).expanduser()
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        return _mapping(yaml.safe_load(file), str(path))


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(result.get(key), Mapping) and isinstance(value, Mapping):
            result[key] = _deep_merge(dict(result[key]), value)
        else:
            result[key] = value
    return result


# Key sets for the strict loader: a typo'd key must fail loudly instead of
# silently running the whole suite on a default nobody chose. Legacy alias
# keys are migrated (or rejected with a pointed error) before these checks
# run, so the sets list only the current spellings.
_EXPERIMENT_KEYS = frozenset({
    "runtime_config", "environment", "agent", "agent_input", "agent_output",
    "agent_model", "supervisor", "run", "track", "harness", "model",
})
_ENVIRONMENT_KEYS = frozenset({
    "map_yaml", "map_load_timeout_seconds", "map_load_poll_seconds",
    "map_post_wait_seconds", "init_timeout_seconds", "setup_player_death",
})
_AGENT_KEYS = frozenset({"method", "goal", "settings", "config", "inherit_defaults"})
_AGENT_INPUT_KEYS = frozenset({
    "perception", "geometry_3d",
    "layout_3d", "event_feedback", "execution_feedback",
    "solution_plan", "solution_language", "obs_image_size", "memory",
})
_MEMORY_KEYS = frozenset({"enabled", "max_chars", "max_images"})
_SUPERVISOR_KEYS = frozenset({"bbox_render_mode"})
_AGENT_OUTPUT_KEYS = frozenset({"grounded_control", "max_actions_per_decision"})
_MODEL_KEYS = frozenset({
    "name", "base_url", "api_key", "proxy_url", "timeout_seconds",
    "connect_timeout_seconds", "total_timeout_seconds",
    "reasoning_effort", "temperature", "max_tokens", "top_p", "top_k", "presence_penalty",
    "provider", "image_detail", "prompt_cache", "response_format", "anti_distillation",
    "retry_attempts", "retry_backoff_seconds", "refusal_retry",
    # Random policy: swap the model call for the built-in no-network
    # heuristic/random callable (see pbench.harnesses.pbench_baseline_harness.random_policy).
    "random",
})
_RUN_KEYS = frozenset({
    "time_limit_seconds", "count_agent_time", "output_dir", "verbose",
    "max_decisions", "max_model_calls", "max_interactions", "output_layout", "run_id",
})


def _reject_unknown(
    values: Mapping[str, Any], allowed: frozenset[str], context: str
) -> None:
    unknown = set(values) - allowed
    if unknown:
        raise ValueError(
            f"unknown key(s) in {context}: {sorted(unknown)}; "
            f"allowed: {sorted(allowed)}"
        )


def config_from_settings(settings: dict, *, runtime_config: Path, map_yaml: Path,
                         output_dir: Path, run_id: str | None = None) -> ExperimentConfig:
    """Instantiate the complete frozen dataclasses; no preset/default lookup."""
    import copy
    value = copy.deepcopy(settings)
    if set(value) != {"agent", "environment", "run"}:
        raise ValueError("frozen config requires agent, environment and run")
    observation = value["environment"].pop("observation")
    if observation.get("obs_image_size") is not None:
        observation["obs_image_size"] = tuple(observation["obs_image_size"])
    environment = EnvironmentConfig(map_yaml=map_yaml, observation=ObservationConfig(**observation),
                                    **value["environment"])
    return ExperimentConfig(runtime_config=runtime_config, environment=environment,
        agent=AgentConfig(**value["agent"]),
        run=RunLoopConfig(**value["run"], output_dir=output_dir, output_layout="direct", run_id=run_id))


def load_experiment_config(path: str | Path, *, check_files: bool = True,
                           records_dir: Path | None = None) -> ExperimentConfig:
    """Load one experiment YAML and its referenced runtime/method configs."""
    config_path = Path(path).expanduser().absolute()
    raw = _load_yaml(config_path)
    if "batch_id" in raw:
        from pbench.experiments.storage import attempt_context, batch_revision
        from pbench.experiments.supervision import RunIntegrityError
        try:
            attempt, meta, invocation, directory = attempt_context(config_path, records_dir=records_dir)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise RunIntegrityError(f"batch identity validation failed: {exc}") from exc
        runtime = directory / "invocations" / f"{invocation['id']}.json"
        map_path = (directory / attempt["map_path"]).resolve()
        settings = meta["config"]
        record_path = config_path.parent / "record.json"
        if record_path.is_file():
            from pbench.io import load_json
            try:
                record = load_json(record_path)
                if record.get("run_id") != attempt["run_id"]:
                    raise RunIntegrityError("record and attempt run identities differ")
                settings, _ = batch_revision(meta, attempt["invocation_id"])
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise RunIntegrityError(f"attempt record validation failed: {exc}") from exc
        if check_files and not map_path.is_file():
            raise FileNotFoundError(map_path)
        return config_from_settings(settings, runtime_config=runtime, map_yaml=map_path,
                                    output_dir=config_path.parent, run_id=attempt["run_id"])
    _reject_unknown(raw, _EXPERIMENT_KEYS, "experiment yaml")
    base = config_path.parent
    if any(key in raw for key in ("track", "harness", "model")):
        if not all(isinstance(raw.get(key), str) for key in ("track", "harness", "model")):
            raise ValueError("composed single runs require track, harness and model names")
        from pbench.experiments.composition import compose
        names = [str((base / raw[key]).resolve()) if (base / raw[key]).is_file() else raw[key]
                 for key in ("track", "harness", "model")]
        combined, budget, _ = compose(*names)
        combined.setdefault("run", {}).update(time_limit_seconds=budget["game_time_seconds"],
                                              **{k: v for k, v in budget.items() if k != "game_time_seconds"})
        raw = _deep_merge(combined, {key: value for key, value in raw.items()
                                    if key not in {"track", "harness", "model"}})

    runtime_config = _resolve_path(
        raw.get("runtime_config"), base=base, context="runtime_config"
    )
    environment_raw = _mapping(raw.get("environment"), "environment")
    if "observation" in environment_raw:
        raise ValueError(
            "environment.observation moved to the top-level agent_input block")
    if "control_mode" in environment_raw:
        raise ValueError(
            "control_mode was removed: the unified egocentric action catalog "
            "replaced the high/low control modes; delete the key to run")
    _reject_unknown(environment_raw, _ENVIRONMENT_KEYS, "environment")
    map_yaml = _resolve_path(
        environment_raw.get("map_yaml"), base=base, context="environment.map_yaml"
    )
    for required in (runtime_config, map_yaml):
        if check_files and not required.is_file():
            raise FileNotFoundError(required)

    agent_raw = _mapping(raw.get("agent"), "agent")
    _reject_unknown(agent_raw, _AGENT_KEYS, "agent")
    method = str(agent_raw.get("method") or "").strip()
    if not method:
        raise ValueError("agent.method is required")
    from pbench.harnesses.registry import harness_module
    try:
        harness_module(method)
    except ValueError as exc:
        raise ValueError(f"unknown agent method {method!r}: {exc}") from exc
    if "config" in agent_raw:
        raise ValueError("agent.config was removed; put implementation settings in a harness YAML")
    if agent_raw.get("inherit_defaults", False) is not False:
        raise ValueError("method defaults were removed; select a harness and model explicitly")
    agent_settings_raw = _mapping(agent_raw.get("settings"), "agent.settings")
    if "model" in agent_settings_raw:
        raise ValueError(
            "agent.settings.model was replaced by the top-level agent_model "
            "block; move model fields there or select a model YAML"
        )
    settings = dict(agent_settings_raw)

    # Flat historical snapshots remain readable. Minimal standalone configs
    # use the same explicit model preset as the new composed entry point.
    if "agent_model" in raw:
        model_settings = _mapping(raw["agent_model"], "agent_model")
    else:
        model_settings = _load_yaml(Path(__file__).resolve().parents[1] /
            "configs/models/close_weights/openai_6_1_sol_xhigh.yaml")["agent_model"]
    _reject_unknown(model_settings, _MODEL_KEYS, "agent_model")
    for key, low, high in (("top_p", 0, 1), ("presence_penalty", -2, 2)):
        value = model_settings.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not math.isfinite(value) or not low <= value <= high):
            raise ValueError(f"agent_model.{key} must be between {low} and {high}, or null")
    top_k = model_settings.get("top_k")
    if top_k is not None and (isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 0):
        raise ValueError("agent_model.top_k must be a nonnegative integer or null")
    image_detail = model_settings.get("image_detail")
    if image_detail is not None and image_detail not in ("low", "high", "auto"):
        raise ValueError("agent_model.image_detail must be low, high, auto or null")
    for key in ("timeout_seconds", "connect_timeout_seconds", "total_timeout_seconds"):
        if key in model_settings:
            value = model_settings[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"agent_model.{key} must be a finite positive number")
    if model_settings.get("provider") is not None:
        from urllib.parse import urlparse

        provider = _mapping(model_settings["provider"], "agent_model.provider")
        _reject_unknown(provider, frozenset({"order", "only", "ignore", "allow_fallbacks",
                                             "require_parameters", "sort", "quantizations"}),
                        "agent_model.provider")
        if urlparse(str(model_settings.get("base_url", ""))).hostname != "openrouter.ai":
            raise ValueError("agent_model.provider requires the OpenRouter endpoint")
        for key in ("allow_fallbacks", "require_parameters"):
            if key in provider and type(provider[key]) is not bool:
                raise ValueError(f"agent_model.provider.{key} must be boolean")
        for key in ("order", "only", "ignore", "quantizations"):
            if key in provider and (not isinstance(provider[key], list)
                                    or any(not isinstance(x, str) or not x for x in provider[key])):
                raise ValueError(f"agent_model.provider.{key} must be a list of nonempty strings")
        if "sort" in provider and provider["sort"] not in ("price", "throughput", "latency"):
            raise ValueError("agent_model.provider.sort must be price, throughput or latency")
        model_settings["provider"] = provider
    from pbench.harnesses.common.model_settings import resolve_model_settings
    settings["model"] = resolve_model_settings(model_settings)

    # Agent input: prompt modules + perception channels + notebook budget.
    input_raw = dict(_mapping(raw.get("agent_input"), "agent_input"))
    if "history_length" in input_raw:
        raise ValueError(
            "history_length was removed: the boundary supplies only the last "
            "transition; carry longer context with the memory policy instead")
    if "object_memory" in input_raw or isinstance(input_raw.get("memory"), bool):
        raise ValueError(
            "harness-managed object_memory was removed: the agent now manages "
            "its own bounded memory through agent_input.memory; "
            "stable object IDs are provided automatically with perception")
    # The subgoal_hints disclosure channel was replaced by the plan channel;
    # both old spellings (including the pre-v49 `subgoals` alias) are hard
    # errors so no run silently loses the channel.
    for removed in ("subgoal_hints", "subgoals"):
        if removed in input_raw:
            raise ValueError(
                f"{removed} was removed: the plan channel replaced subgoal "
                "hints; set solution_plan: true|false instead (plan requires layout_3d)")
    memory_raw = input_raw.pop("memory", None)
    if memory_raw is None:
        memory_raw = {}
    if not isinstance(memory_raw, Mapping):
        raise ValueError(
            "agent_input.memory must be a mapping with "
            "enabled/max_chars/max_images"
        )
    _reject_unknown(memory_raw, _MEMORY_KEYS, "agent_input.memory")
    _reject_unknown(input_raw, _AGENT_INPUT_KEYS, "agent_input")
    # Absent -> the DEFAULT_OBS_IMAGE_SIZE feed (native capture dimensions); an
    # explicit null keeps the native capture resolution instead.
    obs_image_size = input_raw.get(
        "obs_image_size", DEFAULT_OBS_IMAGE_SIZE
    )
    if obs_image_size is not None:
        if (not isinstance(obs_image_size, (list, tuple)) or len(obs_image_size) != 2
                or any(type(v) is not int or v <= 0 for v in obs_image_size)):
            raise ValueError(
                "agent_input.obs_image_size must be a "
                "[width, height] pair of positive integers, or null for "
                "native capture resolution")

    supervisor_raw = _mapping(raw.get("supervisor"), "supervisor")
    _reject_unknown(supervisor_raw, _SUPERVISOR_KEYS, "supervisor")

    output_raw = _mapping(raw.get("agent_output"), "agent_output")
    _reject_unknown(output_raw, _AGENT_OUTPUT_KEYS, "agent_output")

    environment = PortalBenchEnvConfig(
        map_yaml=map_yaml,
        map_load_timeout_seconds=float(environment_raw.get("map_load_timeout_seconds", 60.0)),
        map_load_poll_seconds=float(environment_raw.get("map_load_poll_seconds", 0.05)),
        map_post_wait_seconds=float(environment_raw.get("map_post_wait_seconds", 5.0)),
        init_timeout_seconds=float(environment_raw.get("init_timeout_seconds", 60.0)),
        setup_player_death=bool(environment_raw.get("setup_player_death", True)),
        observation=ObservationConfig(
            console=False,
            event_feedback=bool(input_raw.get("event_feedback", False)),
            execution_feedback=bool(input_raw.get("execution_feedback", True)),
            seen=False,
            predicates=False,
            progress=False,
            perception=bool(input_raw.get("perception", False)),
            geometry_3d=bool(input_raw.get("geometry_3d", False)),
            layout_3d=bool(input_raw.get("layout_3d", False)),
            bbox_render_mode=supervisor_raw.get("bbox_render_mode", "2d"),
            stable_object_ids=bool(input_raw.get("perception", False)),
            solution_plan=bool(input_raw.get("solution_plan", False)),
            solution_language=input_raw.get("solution_language", "zh"),
            obs_image_size=(
                None if obs_image_size is None
                else (int(obs_image_size[0]), int(obs_image_size[1]))
            ),
        ),
    )
    environment.observation.validate_agent_policy()
    if any(input_raw.get(key, False) for key in ("console", "predicates", "progress", "seen")):
        raise ValueError("benchmark inputs do not expose console/predicates/progress/seen; use event_feedback")
    if "history_limit" in settings or "history_length" in settings:
        raise ValueError("history settings were removed; the boundary supplies last_action only")

    run_raw = _mapping(raw.get("run"), "run")
    _reject_unknown(run_raw, _RUN_KEYS, "run")
    output_dir = Path(run_raw.get("output_dir", "data/run_data/vlm")).expanduser()
    if not output_dir.is_absolute():
        output_dir = (base / output_dir).resolve()
    run = RunLoopConfig(
        run_id=run_raw.get("run_id"),
        time_limit_seconds=float(run_raw.get("time_limit_seconds", 300.0)),
        count_agent_time=bool(run_raw.get("count_agent_time", False)),
        output_dir=output_dir,
        output_layout=run_raw.get("output_layout", "unique"),
        verbose=bool(run_raw.get("verbose", False)),
        max_decisions=run_raw.get("max_decisions", 1000),
        max_actions_per_decision=output_raw.get("max_actions_per_decision", 5),
        grounded_control=bool(output_raw.get("grounded_control", False)),
        max_model_calls=run_raw.get("max_model_calls"),
        max_interactions=run_raw.get("max_interactions",
                                     None if "max_model_calls" in run_raw else 300),
    )
    if run.time_limit_seconds <= 0:
        raise ValueError("run.time_limit_seconds must be positive")

    return ExperimentConfig(
        runtime_config=runtime_config,
        environment=environment,
        agent=configure_harness(
            AgentConfig(
                method=method,
                goal=str(agent_raw.get("goal") or DEFAULT_GOAL),
                settings=settings,
            ),
            observation=environment.observation,
            input_settings={"memory": memory_raw},
        ),
        run=run,
    )
