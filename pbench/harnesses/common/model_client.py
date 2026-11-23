from __future__ import annotations

import os
import json
import uuid
import copy
import time
import math
import random
from urllib.parse import urlparse
from pbench.harnesses.common.trace import emit_model_trace
from pbench.io.images import local_image_to_data_url
from pbench.harnesses.common.prompt_cache import resolve_prompt_cache, system_content
from pbench.harnesses.common.response_format import build_response_format
from pbench.harnesses.common.transport_retry import retry_after_seconds, retry_delay
from pbench.harnesses.common.model_recovery import (
    ProviderRefusalError, RefusalRetryBudget, resolve_refusal_retry_policy, error_diagnostics,
)
from pbench.harnesses.common.model_stream import (
    IncompleteModelStreamError, ModelStreamAPIError, receive_generation, transport_hooks, generation_deadline,
)


DEFAULT_VLM_BASE_URL = "https://api.openai.com/v1"
# Network routing is explicit in model YAML; no machine-local relay default.
DEFAULT_VLM_PROXY_URL = None
DEFAULT_VLM_MODEL = "gpt-5.6-terra"
DEFAULT_VLM_TIMEOUT_S = 600.0
DEFAULT_VLM_CONNECT_TIMEOUT_S = 10.0
DEFAULT_VLM_TOTAL_TIMEOUT_S = 1800.0
DEFAULT_VLM_REASONING_EFFORT = "medium"
DEFAULT_VLM_MAX_RETRIES = 7
DEFAULT_VLM_RETRY_BACKOFF_S = 5.0
# Generic client default: temperature 0 for low-randomness decisions;
# max_tokens stays unset (provider default) unless the experiment YAML says
# otherwise. Both are agent_model keys, so every run's model_config
# record shows what was actually sent.
DEFAULT_VLM_TEMPERATURE = 0.0


class ModelOutputError(RuntimeError):
    """A complete, budget-consuming return could not be used as a decision."""
    def __init__(self, category, raw_text):
        self.category, self.raw_text = category, raw_text
        super().__init__(category)

    @property
    def feedback(self):
        if self.category == "model_output_truncated":
            return "Previous output was unreasonably long and was rejected."
        return self.category


class RecoverableModelError(RuntimeError):
    """Service recovery exhausted; propagate to stop the run, never an action."""
    def __init__(self, category, reason='retry_limit'):
        self.category = category
        self.reason = reason
        super().__init__(f"Model request retries exhausted: {category}")


def service_error_category(exc):
    """Classify service failures for the runner without masking harness bugs."""
    if isinstance(exc, (RecoverableModelError, ProviderRefusalError)):
        return exc.category
    import httpx
    import openai
    if not isinstance(exc, (openai.APIError, httpx.TransportError,
                            IncompleteModelStreamError, ModelStreamAPIError)):
        return None
    category, _ = classify_model_error(exc)
    if category in {'billing', 'authentication_or_permission', 'request_configuration',
                    'rate_limit', 'provider_unavailable', 'transport_timeout',
                    'transport_connection', 'incomplete_stream', 'provider_protocol', 'provider_refusal'}:
        return category
    return None


def classify_model_error(exc):
    import httpx
    import openai

    status = getattr(exc, "status_code", None)
    body = getattr(exc, 'body', None)
    error = body.get('error', body) if isinstance(body, dict) else {}
    error = error if isinstance(error, dict) else {}
    if status is None:
        code = error.get('code')
        status = int(code) if str(code).isdigit() else None
    if status == 402:
        return "billing", False
    if status == 401:
        return "authentication_or_permission", False
    codes = {str(error.get(key, '')).lower() for key in ('code', 'type')}
    message = str(error.get('message') or exc).lower()
    refusal_codes = {'safety', 'content_filter', 'content_policy_violation', 'moderation_blocked',
                     'safety_violation', 'content_blocked', 'blocklist',
                     'prohibited_content', 'image_safety'}
    if (codes & refusal_codes or message.strip() == 'safety'
            or any(phrase in message for phrase in (
                'flagged as potentially violating our usage policy',
                'blocked by content filter', 'content policy violation'))):
        return 'provider_refusal', False
    if codes & {'insufficient_quota', 'billing_hard_limit_reached'}:
        return 'billing', False
    if status == 403:
        return 'authentication_or_permission', False
    if status in (400, 404, 405, 422):
        return "request_configuration", False
    if status == 429:
        return "rate_limit", True
    if status in (408, 409, 425) or (status is not None and status >= 500):
        return "provider_unavailable", True
    if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException)):
        return "transport_timeout", True
    if isinstance(exc, (openai.APIConnectionError, httpx.TransportError)):
        return "transport_connection", True
    if isinstance(exc, IncompleteModelStreamError):
        return "incomplete_stream", True
    if isinstance(exc, (ModelStreamAPIError, openai.APIError, json.JSONDecodeError)):
        return "provider_protocol", True
    return "internal_error", False


# One reusable client per (key, base_url, proxy, timeout); a fresh SOCKS
# handshake per decision only added latency.
_CLIENT_CACHE: dict[tuple, object] = {}


def _shared_client(api_key: str, base_url: str, proxy_url: str | None,
                   timeout_s: float, connect_timeout_s: float = DEFAULT_VLM_CONNECT_TIMEOUT_S,
                   total_timeout_s: float = DEFAULT_VLM_TOTAL_TIMEOUT_S):
    from openai import OpenAI

    cache_key = (api_key, base_url, proxy_url, timeout_s, connect_timeout_s, total_timeout_s)
    client = _CLIENT_CACHE.get(cache_key)
    if client is None:
        import httpx

        client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            http_client=httpx.Client(
                proxy=proxy_url or None,
                trust_env=False,
                timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s),
                event_hooks=transport_hooks(total_timeout_s),
            ),
            # Retries are owned by call_llm with batch-friendly backoff;
            # SDK-side retries would silently multiply the attempt count.
            max_retries=0,
        )
        _CLIENT_CACHE[cache_key] = client
    return client


def call_llm(
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    llm_backend: str = "openai",
    temperature: float | None = DEFAULT_VLM_TEMPERATURE,
    max_tokens: int | None = None,
    user_img_paths=None,
    *,
    user_images=None,
    user_image_refs=None,
    api_key: str | None = None,
    base_url: str | None = None,
    proxy_url: str | None = DEFAULT_VLM_PROXY_URL,
    timeout_s: float = DEFAULT_VLM_TIMEOUT_S,
    connect_timeout_s: float = DEFAULT_VLM_CONNECT_TIMEOUT_S,
    total_timeout_s: float = DEFAULT_VLM_TOTAL_TIMEOUT_S,
    reasoning_effort: str = DEFAULT_VLM_REASONING_EFFORT,
    max_retries: int = DEFAULT_VLM_MAX_RETRIES,
    retry_backoff_seconds: float = DEFAULT_VLM_RETRY_BACKOFF_S,
    provider: dict | None = None,
    image_detail: str | None = None,
    prompt_cache: dict | None = None,
    top_p: float | None = None,
    top_k: int | None = None,
    presence_penalty: float | None = None,
    refusal_retry: dict | None = None,
    refusal_retry_budget: RefusalRetryBudget | None = None,
    response_format: dict | None = None,
    output_schema: dict | None = None,
) -> dict:

    refusal_policy = resolve_refusal_retry_policy(refusal_retry)
    refusal_budget = refusal_retry_budget if refusal_retry_budget is not None else RefusalRetryBudget()
    if image_detail is not None and image_detail not in ("low", "high", "auto"):
        raise ValueError("image_detail must be low, high, auto or null")
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    try:
        import httpx
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError(
            "The optional VLM baseline requires 'openai' and 'httpx'."
        ) from exc

    if llm_backend == 'ollama':
        ollama_host = os.getenv(
            "OLLAMA_HOST",
            "http://127.0.0.1:11434",
        ).rstrip("/")
        llm_server_host = f"{ollama_host}/v1"
        api_key = 'ollama'
        effective_proxy_url = None
    elif llm_backend == 'openai':
        llm_server_host = (
            base_url
            or os.getenv('OPENAI_BASE_URL')
            or DEFAULT_VLM_BASE_URL
        )
        api_key = api_key or os.getenv('OPENAI_API_KEY')
        effective_proxy_url = proxy_url or None
        if not api_key and llm_server_host:
            api_key = "not-needed"
        if not api_key:
            raise RuntimeError(
                "An API key is required for the OpenAI VLM backend. Pass "
                "api_key explicitly or set OPENAI_API_KEY."
            )
    else:
        raise ValueError(f"Unsupported llm_backend: {llm_backend}")

    cache_policy = resolve_prompt_cache(
        prompt_cache, base_url=llm_server_host, model_name=model_name)
    user_content = [{'type': 'text', 'text': user_prompt}]

    # 得按照api要求统一成 list[str]
    if user_img_paths is None:
        img_paths: list[str] = []
    elif isinstance(user_img_paths, str):
        img_paths = [user_img_paths]
    else:
        img_paths = list(user_img_paths)

    if user_images is None:
        img_urls = [local_image_to_data_url(img_path) for img_path in img_paths]
    else:
        img_urls = list(user_images)

    for img_url in img_urls:
        user_content.append({
            "type": "image_url",
            "image_url": {"url": img_url, **(
                {"detail": image_detail} if image_detail is not None else {})},
        })

    messages = [
        {"role": "system", "content": system_content(system_prompt, cache_policy)},
        {"role": "user", "content": user_content}
    ]

    request = {
        'model': model_name,
        'stream': True,
        'stream_options': {'include_usage': True},
        'messages': messages,
        'response_format': build_response_format(response_format, output_schema=output_schema,
                                                  model_name=model_name),
        'reasoning_effort': reasoning_effort,
    }
    if urlparse(llm_server_host).hostname == "openrouter.ai":
        # OpenRouter's unified reasoning object supports non-OpenAI models
        # and the model-specific max effort. The SDK merges extra_body into
        # the wire JSON; record that same flattened request below.
        request.pop('reasoning_effort')
        request['extra_body'] = {'reasoning': {'effort': reasoning_effort}}
        if provider is not None:
            request['extra_body']['provider'] = copy.deepcopy(provider)
    elif provider is not None:
        raise ValueError("agent_model.provider requires the OpenRouter endpoint")
    # None means "leave the sampling knob to the provider default" (recorded
    # as null in model_config); the generic client default is 0 and is
    # sent explicitly.
    if temperature is not None:
        request['temperature'] = float(temperature)
    if top_p is not None:
        request["top_p"] = float(top_p)
    if presence_penalty is not None:
        request["presence_penalty"] = float(presence_penalty)
    if top_k is not None:
        if urlparse(llm_server_host).hostname != "openrouter.ai":
            raise ValueError("top_k requires the OpenRouter endpoint")
        request.setdefault("extra_body", {})["top_k"] = int(top_k)
    if max_tokens is not None:
        request['max_tokens'] = int(max_tokens)
    call_id = uuid.uuid4().hex
    audit_request = copy.deepcopy(request)
    audit_request.update(audit_request.pop('extra_body', {}))
    audit_request["messages"][1]["content"] = [
        {"type": "text", "text": user_prompt},
        *(
            [{"type": "image_file", "frame": dict(ref)} for ref in user_image_refs]
            if user_image_refs is not None
            else [{"type": "image_file", "path": str(path)} for path in img_paths]
        ),
    ]
    if image_detail is not None:
        audit_request["image_detail"] = image_detail
        for part in audit_request["messages"][1]["content"][1:]:
            part["detail"] = image_detail

    if any(not math.isfinite(value) or value <= 0
           for value in (timeout_s, connect_timeout_s, total_timeout_s)):
        raise ValueError("Model timeouts must be positive")
    if (isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0
            or not math.isfinite(retry_backoff_seconds) or retry_backoff_seconds < 0):
        raise ValueError('Model retries must be a nonnegative integer and backoff finite/nonnegative')
    client = _shared_client(api_key, llm_server_host, effective_proxy_url,
                            timeout_s, connect_timeout_s, total_timeout_s)
    deadline = time.monotonic() + total_timeout_s
    attempt = transient_retries = refusal_retries = 0
    while True:
        attempt += 1
        emit_model_trace({"type": "model_request", "call_id": call_id,
                          "attempt": attempt, "request": audit_request})
        api_started = time.monotonic()
        progress = {}
        try:
            with generation_deadline(deadline):
                response, metadata = receive_generation(client, request, progress)
        except Exception as exc:
            category, retryable = classify_model_error(exc)
            wait = None
            refusal_stop = None
            retry_after = None
            service_stop = ('decision_deadline' if time.monotonic() >= deadline else 'retry_limit') if retryable else None
            if category == 'provider_refusal':
                if refusal_retries >= len(refusal_policy['delays_seconds']):
                    refusal_stop = 'decision_retry_limit'
                elif refusal_budget.used >= refusal_policy['max_run_retries']:
                    refusal_stop = 'run_retry_limit'
                else:
                    wait = (refusal_policy['delays_seconds'][refusal_retries]
                            + random.uniform(0, refusal_policy['jitter_seconds']))
                    if time.monotonic() + wait >= deadline:
                        wait, refusal_stop = None, 'decision_deadline'
            elif retryable and transient_retries < max(0, int(max_retries)):
                retry_after = retry_after_seconds(exc)
                wait = retry_delay(transient_retries, retry_backoff_seconds, retry_after)
                if time.monotonic() + wait >= deadline:
                    wait = None
                    service_stop = 'decision_deadline'
            recovery = 'retry' if wait is not None else 'stop_run'
            diagnostics = error_diagnostics(exc, progress, secrets=(api_key,))
            # The diagnostic snapshot owns partial text and provider metadata.
            stream_progress = {k: v for k, v in progress.items() if k not in {
                'partial_text', 'partial_text_truncated', 'usage', 'model', 'provider',
                'response_id', 'finish_reason'}}
            emit_model_trace({
                "type": "model_error", "call_id": call_id, "attempt": attempt,
                "api_seconds": time.monotonic() - api_started,
                "error_type": type(exc).__name__, "error_category": category,
                "retryable": retryable or category == 'provider_refusal', "response_complete": False,
                "status_code": getattr(exc, "status_code", None),
                "recovery": recovery, "retry_delay_seconds": wait,
                "retry_after_seconds": retry_after,
                "service_stop_reason": service_stop if retryable and wait is None else None,
                "transport_retry_policy_version": 1,
                "transient_retries_used": transient_retries,
                "refusal_retries_used": refusal_retries,
                "run_refusal_retries_used": refusal_budget.used,
                "refusal_stop_reason": refusal_stop,
                "refusal_retry_policy_version": refusal_policy['version'],
                "diagnostics": diagnostics,
                "stream_progress": stream_progress,
            })
            if wait is not None:
                sleep_started = time.monotonic()
                time.sleep(wait)
                emit_model_trace({'type': 'model_retry_wait', 'call_id': call_id,
                    'attempt': attempt, 'error_category': category,
                    'planned_seconds': wait,
                    'actual_seconds': max(0.0, time.monotonic() - sleep_started)})
                # A scheduler delay must not silently extend the decision deadline.
                if time.monotonic() >= deadline:
                    if category == 'provider_refusal':
                        raise ProviderRefusalError('decision_deadline') from exc
                    raise RecoverableModelError(category, 'decision_deadline') from exc
                if category == 'provider_refusal':
                    refusal_retries += 1
                    refusal_budget.used += 1
                else:
                    transient_retries += 1
                continue
            if category == 'provider_refusal':
                raise ProviderRefusalError(refusal_stop) from exc
            if not retryable:
                raise
            raise RecoverableModelError(category, service_stop) from exc
        # Completion, not local parsing success, consumes one model opportunity.
        emit_model_trace({"type": "model_response", "call_id": call_id,
                          "attempt": attempt, "response_complete": True,
                          "output_complete": metadata.get("finish_reason") != "length",
                          "max_tokens": max_tokens,
                          "refusal_retries_used": refusal_retries,
                          "run_refusal_retries_used": refusal_budget.used,
                          "api_seconds": time.monotonic() - api_started,
                          "raw_text": response, "stream_progress": progress, **metadata})
        try:
            # A budget-limited return is unusable even when its prefix is valid
            # JSON. Keep the complete transport response and billing above.
            if metadata.get("finish_reason") == "length":
                raise ModelOutputError("model_output_truncated", response)
            if not response.strip():
                raise ModelOutputError("empty_output", response)
            return json.loads(response)
        except (json.JSONDecodeError, ModelOutputError) as exc:
            category = "invalid_json" if isinstance(exc, json.JSONDecodeError) else exc.category
            emit_model_trace({"type": "model_error", "call_id": call_id,
                              "attempt": attempt, "api_seconds": 0.0,
                              "error_type": type(exc).__name__, "error_category": category,
                              "retryable": False, "response_complete": True,
                              "finish_reason": metadata.get("finish_reason"),
                              "max_tokens": max_tokens,
                              "recovery": "skip_decision", "raw_text": response})
            raise ModelOutputError(category, response) from exc
