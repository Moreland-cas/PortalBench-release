"""The native stateless VLM agent for the PortalBench high-level API."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from pbench.harnesses.pbench_baseline_harness.actions import (
    MAX_ACTIONS_PER_DECISION,
    Action,
    ActionBatch,
    decision_schema,
    validate_json,
)
from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.harnesses.pbench_baseline_harness.observation import ModelObservation as AgentObservation
from pbench.harnesses.pbench_baseline_harness.memory import MemoryBudget
from pbench.harnesses.pbench_baseline_harness.memory import (
    DEFAULT_MEMORY_MAX_CHARS,
    DEFAULT_MEMORY_MAX_IMAGES,
)
from pbench.harnesses.common.model_client import (
    DEFAULT_VLM_BASE_URL,
    DEFAULT_VLM_MAX_RETRIES,
    DEFAULT_VLM_MODEL,
    DEFAULT_VLM_PROXY_URL,
    DEFAULT_VLM_REASONING_EFFORT,
    DEFAULT_VLM_RETRY_BACKOFF_S,
    DEFAULT_VLM_TEMPERATURE,
    DEFAULT_VLM_TIMEOUT_S,
    DEFAULT_VLM_CONNECT_TIMEOUT_S,
    DEFAULT_VLM_TOTAL_TIMEOUT_S,
    ModelOutputError,
    call_llm,
)
from pbench.harnesses.common.model_recovery import RefusalRetryBudget, resolve_refusal_retry_policy
from pbench.harnesses.common.prompt_cache import resolve_prompt_cache
from pbench.harnesses.common.response_format import resolve_response_format, build_response_format
from pbench.io import (to_jsonable)
from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
from pbench.harnesses.pbench_baseline_harness.prompts import DEFAULT_GOAL, build_agent_system_prompt
from pbench.harnesses.pbench_baseline_harness.context import agent_message_payload, observation_image_payloads
from pbench.harnesses.pbench_baseline_harness.random_policy import (
    DEFAULT_RANDOM_MODEL_NAME,
    RandomHeuristicLlm,
    parse_random_settings,
)


LlmCallable = Callable[..., Mapping[str, Any] | None]


class NativeAgent:
    """Choose a validated action list from each current observation.

    The agent deliberately performs one VLM call per decision and holds no
    cross-decision reasoning state: the notebook arrives inside the observation and the
    authored update leaves through ``last_memory_update`` for the run loop to
    validate and carry. Task completion is deliberately owned by the
    environment, not the model. Only an operational refusal-retry counter is
    retained across decisions, with a separate budget for each run.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_VLM_MODEL,
        global_goal: str = DEFAULT_GOAL,
        verbose: bool = False,
        api_key: str | None = None,
        base_url: str = DEFAULT_VLM_BASE_URL,
        proxy_url: str | None = DEFAULT_VLM_PROXY_URL,
        timeout_s: float = DEFAULT_VLM_TIMEOUT_S,
        reasoning_effort: str = DEFAULT_VLM_REASONING_EFFORT,
        temperature: float | None = DEFAULT_VLM_TEMPERATURE,
        max_tokens: int | None = None,
        max_retries: int = DEFAULT_VLM_MAX_RETRIES,
        retry_backoff_seconds: float = DEFAULT_VLM_RETRY_BACKOFF_S,
        llm_callable: LlmCallable = call_llm,
        memory_budget: MemoryBudget | None = None,
        max_actions_per_decision: int = MAX_ACTIONS_PER_DECISION,
        grounded_control: bool = False,
        prompt_policy: PromptPolicy | None = None,
        time_limit_seconds: float | None = None,
        max_model_calls: int | None = None,
        max_interactions: int | None = None,
        count_agent_time: bool = False,
        provider: dict | None = None,
        image_detail: str | None = None,
        prompt_cache: dict | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        presence_penalty: float | None = None,
        connect_timeout_s: float = DEFAULT_VLM_CONNECT_TIMEOUT_S,
        total_timeout_s: float = DEFAULT_VLM_TOTAL_TIMEOUT_S,
        refusal_retry: dict | None = None,
        response_format: dict | None = None,
        anti_distillation: bool = False,
    ):
        self.model_name = model_name
        if not isinstance(anti_distillation, bool):
            raise ValueError('anti_distillation must be a boolean')
        self.anti_distillation = anti_distillation
        self.response_format = resolve_response_format(response_format)
        self.global_goal = global_goal
        self.verbose = verbose
        self.api_key = api_key
        self.base_url = base_url
        self.proxy_url = proxy_url
        self.timeout_s = timeout_s
        self.connect_timeout_s = connect_timeout_s
        self.total_timeout_s = total_timeout_s
        self.reasoning_effort = reasoning_effort
        self.provider = provider
        self.top_p = top_p
        self.top_k = top_k
        self.presence_penalty = presence_penalty
        self.image_detail = image_detail
        self.prompt_cache = resolve_prompt_cache(
            prompt_cache, base_url=base_url, model_name=model_name)
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.refusal_retry = resolve_refusal_retry_policy(refusal_retry)
        self._llm = llm_callable
        self.memory_budget = memory_budget or MemoryBudget()
        self.max_actions_per_decision = max_actions_per_decision
        self.grounded_control = bool(grounded_control)
        self.output_schema = decision_schema(max_actions=self.max_actions_per_decision,
                                             include_grounded=self.grounded_control,
                                             anti_distillation=self.anti_distillation)
        if not self.memory_budget.enabled:
            self.output_schema['properties'].pop('memory')
        else:
            self.output_schema['required'].append('memory')
        self.request_response_format = build_response_format(self.response_format,
            output_schema=self.output_schema, model_name=self.model_name)
        prompt_policy = prompt_policy or PromptPolicy()

        evidence = []
        if prompt_policy.execution_feedback:
            evidence.append("action_feedback.last_actions execution feedback")
        if prompt_policy.event_feedback:
            evidence.append("event feedback")
        evidence.append("an unchanged scene across views")
        decision_procedure = (
            "# Decision procedure\n\n"
            "Use the current image and evidence to advance the goal or resolve "
            "uncertainty under the decision rules. "
            "If " + " or ".join(evidence) + " shows failure or no progress, "
            "reassess the target, preconditions, or viewpoint before repeating. "
            "If a target is out of view, use a supported action to inspect it.")
        self.system_prompt = build_agent_system_prompt(
            goal=global_goal,
            memory_budget=self.memory_budget,
            max_actions=self.max_actions_per_decision,
            grounded_control=self.grounded_control,
            policy=prompt_policy,
            budget_seconds=time_limit_seconds,
            max_model_calls=max_model_calls,
            max_interactions=max_interactions,
            count_agent_time=count_agent_time,
            decision_procedure=decision_procedure,
            anti_distillation=self.anti_distillation,
        )
        self.reset()

    def reset(self) -> None:
        self.refusal_retry_budget = RefusalRetryBudget()
        self.agent_step = 0
        self.last_raw_response: dict[str, Any] | None = None
        self.last_action: ActionBatch | None = None
        self.last_decision_error = ""
        self.last_request = None
        self.last_memory_update: Any = None

    def _build_user_prompt(self, obs: AgentObservation) -> str:
        return json.dumps(agent_message_payload(obs), ensure_ascii=False,
                          separators=(",", ":"))

    def _parse_decision(
        self,
        raw: Mapping[str, Any] | None,
    ) -> tuple[ActionBatch | None, str]:
        if not isinstance(raw, Mapping):
            return None, "The VLM response must be a JSON object."

        # Memory is validated independently by the memory channel.
        canonical = {key: item for key, item in raw.items() if key != "memory"}
        try:
            batch = ActionBatch.from_value(canonical)
            batch.validate(max_actions=self.max_actions_per_decision,
                           allow_grounded=self.grounded_control)
            validate_json(
                canonical,
                decision_schema(max_actions=self.max_actions_per_decision,
                                include_grounded=self.grounded_control,
                                anti_distillation=self.anti_distillation))
        except (TypeError, ValueError) as exc:
            return None, str(exc)
        return batch, ""

    def __call__(self, obs: AgentObservation) -> ActionBatch | None:
        self.last_raw_response = None
        self.last_action = None
        self.last_decision_error = ""
        self.last_memory_update = None
        self.agent_step += 1
        self.last_request = {"system_prompt": self.system_prompt,
                             "user_prompt": self._build_user_prompt(obs),
                             "frame_ref": obs.frame_ref, "model": self.model_name}
        payloads = observation_image_payloads(obs)
        refs = [dict(ref) for _, ref in payloads]
        self.last_request["images"] = refs
        try:
            response = self._request(refs, payloads)
        except ModelOutputError as exc:
            self.last_decision_error = exc.feedback
            self.last_raw_response = getattr(exc, "raw_text", None)
            return None
        raw = dict(response) if isinstance(response, Mapping) else None
        if raw is not None and self.memory_budget.enabled:
            self.last_memory_update = raw.get("memory")
        action, action_error = self._parse_decision(raw)
        self.last_raw_response = raw
        self.last_action = action
        self.last_decision_error = action_error
        if action_error:
            from pbench.harnesses.common.trace import emit_model_trace
            emit_model_trace({"type": "model_output_error", "error_category": "invalid_action",
                              "response_complete": True, "recovery": "skip_decision",
                              "error": action_error})
        return action

    def _request(self, refs, payloads):
        return self._llm(
            model_name=self.model_name,
            system_prompt=self.system_prompt,
            user_prompt=self.last_request["user_prompt"],
            user_images=[url for url, _ in payloads],
            user_image_refs=refs,
            api_key=self.api_key,
            base_url=self.base_url,
            proxy_url=self.proxy_url,
            timeout_s=self.timeout_s,
            connect_timeout_s=self.connect_timeout_s,
            total_timeout_s=self.total_timeout_s,
            reasoning_effort=self.reasoning_effort,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            max_retries=self.max_retries,
            retry_backoff_seconds=self.retry_backoff_seconds,
            refusal_retry=self.refusal_retry,
            refusal_retry_budget=self.refusal_retry_budget,
            response_format=self.response_format,
            output_schema=self.output_schema,
            **({"provider": self.provider} if self.provider is not None else {}),
            **{key: getattr(self, key) for key in ("top_p", "top_k", "presence_penalty")
               if getattr(self, key) is not None},
            **({"image_detail": self.image_detail} if self.image_detail is not None else {}),
            **({"prompt_cache": self.prompt_cache} if self.prompt_cache is not None else {}),
        )


def create_agent(config: AgentConfig) -> NativeAgent:
    from pbench.harnesses.common.model_settings import model_request_kwargs, resolve_model_settings
    settings = config.settings
    model = resolve_model_settings(settings.get("model") or {})
    memory = dict(settings.get("memory_budget") or {})
    # The random policy swaps the network call for the built-in no-network
    # callable; everything else (prompts, parsing, validation, tracing) stays
    # identical.
    random_policy = parse_random_settings(model)
    llm_callable = call_llm
    if random_policy is not None:
        llm_callable = RandomHeuristicLlm(
            model_name=str(model.get("name") or DEFAULT_RANDOM_MODEL_NAME),
            max_actions=int(
                settings.get("max_actions_per_decision", MAX_ACTIONS_PER_DECISION)),
            memory_enabled=bool(memory.get("enabled", True)),
            grounded_control=bool(settings.get("grounded_control", False)),
            seed=random_policy.seed,
            random_ratio=random_policy.random_ratio,
            latency_seconds=random_policy.latency_seconds,
            doors_headstart=random_policy.doors_headstart,
        )
    return NativeAgent(
        **model_request_kwargs(model),
        anti_distillation=model['anti_distillation'],
        global_goal=config.goal,
        verbose=bool(settings.get("verbose", False)),
        llm_callable=llm_callable,
        memory_budget=MemoryBudget(
            enabled=bool(memory.get("enabled", True)),
            max_chars=int(memory.get("max_chars", DEFAULT_MEMORY_MAX_CHARS)),
            max_images=int(memory.get("max_images", DEFAULT_MEMORY_MAX_IMAGES)),
        ),
        max_actions_per_decision=int(
            settings.get("max_actions_per_decision", MAX_ACTIONS_PER_DECISION)),
        grounded_control=bool(settings.get("grounded_control", False)),
        # Run budgets, injected by the experiment layer so the agent's
        # prompt states the limits that will actually be enforced.
        time_limit_seconds=(
            float(settings["time_limit_seconds"])
            if settings.get("time_limit_seconds") is not None
            else None
        ),
        max_interactions=settings.get("max_interactions"),
        max_model_calls=(
            int(settings["max_model_calls"])
            if settings.get("max_model_calls") is not None
            else None
        ),
        count_agent_time=bool(settings.get("count_agent_time", False)),
        prompt_policy=(
            PromptPolicy(**settings["prompt_policy"])
            if isinstance(settings.get("prompt_policy"), Mapping)
            else settings.get("prompt_policy")
        ),
    )
