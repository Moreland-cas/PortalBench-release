"""Transport-level tests use the real SDK with a local in-memory HTTP transport."""
import json

import httpx
import openai
import pytest

from pbench.harnesses.common import model_client as client_module
from pbench.harnesses.common.model_stream import transport_hooks
from pbench.harnesses.pbench_baseline_harness.decision import NativeAgent
from pbench.harnesses.common.trace import record_model_calls
from tests.baselines.test_agent_protocol import observation


def event(content=None, finish=None, **extra):
    return {"id": "test-id", "model": "test-model", "object": "chat.completion.chunk",
            "created": 1, "choices": [{"index": 0, "delta": {"content": content},
                                       "finish_reason": finish}], **extra}


def sse(*events, done=True):
    data = b": OPENROUTER PROCESSING\n\n"
    data += b"".join(b"data: " + json.dumps(item).encode() + b"\n\n" for item in events)
    return data + (b"data: [DONE]\n\n" if done else b"")


def invoke(monkeypatch, responses, *, native=False, model_name="test", **model_kwargs):
    requests, records = [], []
    pending = iter(responses)

    def handle(request):
        requests.append(json.loads(request.content))
        result = next(pending)
        if isinstance(result, BaseException):
            raise result
        status, body = result
        return httpx.Response(status, stream=httpx.ByteStream(body), headers={
            "content-type": "text/event-stream" if status == 200 else "application/json"})

    with openai.OpenAI(api_key="test", base_url="https://test/v1", max_retries=0,
                       http_client=httpx.Client(transport=httpx.MockTransport(handle),
                                                event_hooks=transport_hooks(1800))) as client:
        monkeypatch.setattr(client_module, "_shared_client", lambda *a: client)
        monkeypatch.setattr(client_module.time, "sleep", lambda _: None)
        with record_model_calls(records.append):
            if native:
                agent = NativeAgent(api_key="test", proxy_url=None, max_retries=1)
                result = agent(observation())
            else:
                result = client_module.call_llm(model_name, "system", "user", api_key="test",
                                                proxy_url=None, max_retries=1, **model_kwargs)
    return result, requests, records


@pytest.mark.parametrize("detail", [None, "low", "high", "auto"])
def test_image_detail_reaches_every_attachment_and_redacted_trace(monkeypatch, detail):
    urls = ["data:image/jpeg;base64,current", "data:image/jpeg;base64,memory"]
    refs = [{"env_step": 4}, {"env_step": 1}]
    _, requests, records = invoke(
        monkeypatch, [(200, sse(event('{}', finish="stop")))],
        image_detail=detail, user_images=urls, user_image_refs=refs,
        base_url="https://openrouter.ai/api/v1")
    parts = requests[0]["messages"][1]["content"][1:]
    assert len(parts) == 2
    for part, url in zip(parts, urls):
        assert part["image_url"] == {"url": url, **({"detail": detail} if detail else {})}
    audit = records[0]["request"]
    assert audit.get("image_detail") == detail
    assert "base64" not in json.dumps(audit)
    assert audit["messages"][1]["content"][1:] == [
        {"type": "image_file", "frame": ref, **({"detail": detail} if detail else {})}
        for ref in refs]


def test_real_sdk_joins_fragments_and_keeps_usage(monkeypatch):
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    payload = sse(event('{"ok":'), event('true}', finish="stop"),
                  {"id": "test-id", "model": "test-model", "created": 1,
                   "object": "chat.completion.chunk", "choices": [], "usage": usage})
    result, requests, records = invoke(monkeypatch, [(200, payload)])
    assert result == {"ok": True}
    assert requests[0]["stream"] is True
    assert records[-1]["usage"]["total_tokens"] == 15
    assert records[-1]["response_complete"] is True
    assert records[-1]["stream_progress"]["transport_bytes"] > 0


@pytest.mark.parametrize("name, policy, control", [
    ("anthropic/claude-opus-5.5", None, None),
    ("anthropic/claude-opus-5.5", {"type": "ephemeral"}, {"type": "ephemeral"}),
    ("qwen/qwen3.8-27b", {"type": "ephemeral", "ttl": "5m"}, {"type": "ephemeral"}),
    ("anthropic/claude-opus-5.5", {"type": "ephemeral", "ttl": "1h"},
     {"type": "ephemeral", "ttl": "1h"}),
])
def test_prompt_cache_wire_and_audit_survive_retry(monkeypatch, name, policy, control):
    _, requests, records = invoke(monkeypatch, [
        (200, sse(event('{"ok":false}'), done=False)),
        (200, sse(event('{}', finish="stop"))),
    ], base_url="https://openrouter.ai/api/v1", prompt_cache=policy, model_name=name,
        user_images=["data:image/jpeg;base64,current"])
    expected = "system" if control is None else [
        {"type": "text", "text": "system", "cache_control": control}]
    assert requests[0] == requests[1]
    assert requests[0]["messages"][0] == {"role": "system", "content": expected}
    assert requests[0]["messages"][1]["content"] == [
        {"type": "text", "text": "user"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,current"}},
    ]
    audit = records[0]["request"]
    assert audit["messages"][0]["content"] == expected
    assert "cache_control" not in json.dumps(audit["messages"][1])
    assert "base64" not in json.dumps(audit)
    assert all("request_fingerprint" not in r for r in records)


def test_direct_client_rejects_cache_on_unsupported_endpoint():
    with pytest.raises(ValueError, match="prompt_cache requires the OpenRouter endpoint"):
        client_module.call_llm("test", "system", "user", api_key="test",
                               base_url="https://example.test/v1",
                               prompt_cache={"type": "ephemeral"})


def test_missing_finish_marker_retries_without_counting_partial_output(monkeypatch):
    result, _, records = invoke(monkeypatch, [
        (200, sse(event('{"ok":false}'), done=False)),
        (200, sse(event('{"ok":true}', finish="stop")))])
    assert result == {"ok": True}
    assert [r["type"] for r in records].count("model_response") == 1
    error = next(r for r in records if r["type"] == "model_error")
    assert error["error_category"] == "incomplete_stream"
    assert error["stream_progress"]["content_chars"] > 0


def test_midstream_provider_error_uses_error_code(monkeypatch):
    bad = event(None, finish="error", error={"code": 503, "message": "unavailable"})
    _, _, records = invoke(monkeypatch, [
        (200, sse(bad)), (200, sse(event('{}', finish="stop")))])
    assert next(r for r in records if r["type"] == "model_error")["error_category"] == "provider_unavailable"


@pytest.mark.parametrize("body, category", [("", "empty_output"), ("not json", "invalid_json")])
def test_complete_bad_output_is_counted_and_native_skips_action(monkeypatch, body, category):
    result, requests, records = invoke(monkeypatch, [(200, sse(event(body, finish="stop")))], native=True)
    assert result is None
    assert len(requests) == 1
    assert [r["type"] for r in records].count("model_response") == 1
    assert records[-1]["error_category"] == category
    assert records[-1]["recovery"] == "skip_decision"


@pytest.mark.parametrize("body", ['', '{"actions":', '{"actions":[],"memory":{"text":"discard me"}}'])
def test_budget_truncation_never_parses_actions_or_retries_and_keeps_billing(monkeypatch, body):
    usage = {"prompt_tokens": 20, "completion_tokens": 32, "total_tokens": 52,
             "completion_tokens_details": {"reasoning_tokens": 24}, "cost": 0.012}
    payload = sse(event(body, finish="length"),
                  {"id": "test-id", "model": "test-model", "created": 1,
                   "object": "chat.completion.chunk", "choices": [], "usage": usage})
    # The real SDK returns an ordinary completed stream, not an HTTP error.
    result, requests, records = invoke(monkeypatch, [(200, payload)], native=True)
    assert result is None and len(requests) == 1
    responses = [r for r in records if r["type"] == "model_response"]
    assert len(responses) == 1
    response = responses[0]
    assert response["raw_text"] == body
    assert response["response_complete"] is True and response["output_complete"] is False
    assert response["usage"]["completion_tokens"] == 32
    assert response["usage"]["cost"] == 0.012
    assert response["finish_reason"] == "length"
    error = records[-1]
    assert error["error_category"] == "model_output_truncated"
    assert error["retryable"] is False and error["recovery"] == "skip_decision"
    assert not any(r["type"] == "model_retry_wait" for r in records)


def test_max_tokens_is_sent_without_changing_effort(monkeypatch):
    _, requests, _ = invoke(monkeypatch, [(200, sse(event('{}', finish="stop")))],
                            max_tokens=32768, reasoning_effort="xhigh")
    assert requests[0]["max_tokens"] == 32768
    assert requests[0]["reasoning_effort"] == "xhigh"


@pytest.mark.parametrize("truncations,last_valid", [(1, True), (3, True), (3, False)])
def test_truncation_consumes_interactions_preserves_memory_and_feedback_reaches_next_call(tmp_path, monkeypatch, truncations, last_valid):
    from dataclasses import replace
    from pbench.experiments.runner import ExpRunner
    from pbench.eval.runlog import parse_run_log
    from pbench.harnesses.pbench_baseline_harness.agent import BaselineHarness
    from pbench.harnesses.pbench_baseline_harness.memory import AgentMemory
    from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config

    action = {"observation": "", "reasoning": "",
              "actions": [{"name": "turn", "arguments": {"direction": "right", "degrees": 1}}],
              "memory": {"text": "discard me", "images": []}}
    usage = {"prompt_tokens": 10, "completion_tokens": 32, "total_tokens": 42, "cost": 0.01}
    responses = [sse(event(json.dumps(action), finish="length", usage=usage))] * truncations
    if last_valid:
        responses.append(sse(event(json.dumps({**action, "memory": {"text": "next", "images": []}}),
                                   finish="stop", usage=usage)))
    pending = iter(responses)
    total_calls = truncations + int(last_valid)
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, stream=httpx.ByteStream(next(pending)),
                              headers={"content-type": "text/event-stream"})

    with openai.OpenAI(api_key="test", base_url="https://test/v1", max_retries=0,
                       http_client=httpx.Client(transport=httpx.MockTransport(handle))) as client:
        monkeypatch.setattr(client_module, "_shared_client", lambda *a: client)
        agent = NativeAgent(api_key="test", proxy_url=None, max_tokens=32)
        prompt = agent.system_prompt
        harness = BaselineHarness(agent)
        harness.memory = AgentMemory(text="keep")
        clock = Clock()
        config = make_config(tmp_path)
        config = replace(config, run=replace(config.run, max_interactions=total_calls))
        run = ExpRunner(Runtime(), config, agent=harness, monotonic=clock,
                        agent_env_factory=lambda runtime, config, executor:
                        AgentEnvironment(runtime, config, executor, clock))
        try:
            run.start()
            for interaction in range(1, truncations + 1):
                assert run.infer_action().action is None
                observation = run.execute_pending_action()
                assert run.interaction_count == interaction and run.model_call_count == interaction
                assert run.environment.step_count == 0
                assert run.is_finished == (not last_valid and interaction == truncations)
                assert harness.memory.text == "keep" and agent.last_memory_update is None
                feedback = observation.last_actions[0]["execution"]
                assert feedback["status"] == "rejected"
                assert "unreasonably long" in json.dumps(feedback)
                assert "32" not in json.dumps(feedback)
            if last_valid:
                assert run.infer_action().action is not None
                assert "unreasonably long" in json.dumps(requests[1]["messages"])
                assert "keep" in json.dumps(requests[1]["messages"])
                run.execute_pending_action()
            summary = run.finish()
            assert summary["stop_reason"] == ("completed" if last_valid else "interaction_limit")
            assert summary["interaction_count"] == total_calls and summary["model_call_count"] == total_calls
            assert len(requests) == total_calls and agent.system_prompt == prompt
            log = parse_run_log(run.log_path)
            assert log.usage.calls == total_calls
            assert log.usage.reported_cost_usd == pytest.approx(0.01 * total_calls)
            assert log.model_error_categories == {"model_output_truncated": truncations}
        finally:
            if not run.summary:
                run.stop()


def test_repeated_network_failure_stops_native_agent(monkeypatch):
    with pytest.raises(client_module.RecoverableModelError) as caught:
        invoke(monkeypatch, [httpx.ReadTimeout("test"),
                            httpx.ReadTimeout("test")], native=True)
    assert caught.value.category == 'transport_timeout'
    assert caught.value.reason == 'retry_limit'


def test_billing_failure_is_fatal_and_not_retried(monkeypatch):
    with pytest.raises(openai.APIStatusError) as caught:
        invoke(monkeypatch, [(402, b'{"error":{"message":"insufficient credits","code":402}}')], native=True)
    assert caught.value.status_code == 402


def test_stream_billing_failure_is_also_fatal(monkeypatch):
    with pytest.raises(openai.APIError):
        invoke(monkeypatch, [(200, sse(event(None, finish="error", error={
            "code": 402, "message": "insufficient credits"})))], native=True)


def test_broken_sse_json_is_transport_protocol_error_not_model_output(monkeypatch):
    _, _, records = invoke(monkeypatch, [
        (200, b"data: {broken event\n\n"),
        (200, sse(event('{}', finish="stop")))])
    error = next(r for r in records if r["type"] == "model_error")
    assert error["error_category"] == "provider_protocol"
    assert error["response_complete"] is False
    assert [r["type"] for r in records].count("model_response") == 1


def test_heartbeat_cannot_extend_total_deadline_forever(monkeypatch):
    from pbench.harnesses.common import model_stream
    from pbench.harnesses.common.model_stream import _ActivityStream
    now = iter([2.0])
    monkeypatch.setattr(model_stream.time, "monotonic", lambda: next(now))
    state = {"started": 0, "transport_bytes": 0}
    stream = _ActivityStream(httpx.ByteStream(b": heartbeat\n\n"),
                             httpx.Request("POST", "https://test"), state, 1)
    with pytest.raises(httpx.ReadTimeout):
        list(stream)
    assert state["transport_bytes"] > 0


def test_recovered_request_consumes_only_one_interaction_and_return(tmp_path, monkeypatch):
    from dataclasses import replace
    from pbench.experiments.runner import ExpRunner
    from tests.baselines.test_vlm_native import _ScriptedClient, _completion, _timeout_error
    from tests.support.experiment import Runtime, Clock, AgentEnvironment, make_config

    client = _ScriptedClient([_timeout_error(), _completion(json.dumps({"observation": "", "reasoning": "",
        "actions": [{"name": "turn", "arguments": {"direction": "right", "degrees": 1}}]}))])
    monkeypatch.setattr(client_module, "_shared_client", lambda *a: client)
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)
    runtime, clock = Runtime(), Clock()
    class OpenEndedEnvironment(AgentEnvironment):
        def step(self, *args, **kwargs):
            result = super().step(*args, **kwargs)
            self.completed = False
            return result

    config = make_config(tmp_path)
    config = replace(config, run=replace(config.run, max_model_calls=1))
    run = ExpRunner(runtime, config, agent=NativeAgent(api_key="test", proxy_url=None, max_retries=1),
                        monotonic=clock, agent_env_factory=lambda runtime, config, executor:
                        OpenEndedEnvironment(runtime, config, executor, clock))
    try:
        assert run.start().remaining_interactions == 300
        assert run.infer_action().action is not None
        final = run.execute_pending_action()
        assert final.remaining_interactions == 299
        assert run.model_call_count == 1 and run.stop_reason == "model_call_limit"
        assert client.calls == 2
    finally:
        run.stop()
