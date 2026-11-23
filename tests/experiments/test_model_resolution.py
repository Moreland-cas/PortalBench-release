"""Preflight and actual requests must resolve the same model/network settings."""
from pathlib import Path

import pytest

from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.harnesses.pbench_baseline_harness.decision import create_agent
from pbench.experiments.composition import compose
from pbench.experiments.batch_config import dump_config
from pbench.experiments import scheduler


@pytest.mark.parametrize("proxy", ["omitted", None, "http://127.0.0.1:28080"])
@pytest.mark.parametrize("preset", ["openai_6_1_sol_xhigh", "anthropic_opus_5_5_xhigh", "qwen3_8_27b_xhigh"])
def test_preflight_and_agent_send_identical_effective_parameters(tmp_path, monkeypatch, proxy, preset):
    template, _, _ = compose("main", "pbench_baseline_harness", preset)
    if proxy == "omitted":
        template["agent_model"].pop("proxy_url")
    else:
        template["agent_model"]["proxy_url"] = proxy
    template["agent_model"].update(connect_timeout_seconds=7, total_timeout_seconds=123,
                                    timeout_seconds=45, retry_attempts=2, retry_backoff_seconds=0.5,
                                    refusal_retry={'delays_seconds': [1, 2], 'jitter_seconds': 0.25,
                                                   'max_run_retries': 3})
    runtime = tmp_path / "runtime.yaml"
    start = tmp_path / "start"
    start.write_text("#!/bin/sh\nexit 0\n")
    start.chmod(0o755)
    runtime.write_text(f"runtime:\n  game_folder: {tmp_path.as_posix()}\n", encoding="utf-8")
    monkeypatch.setattr(scheduler.shutil, "which", lambda tool: str(Path("/usr/bin") / tool))
    monkeypatch.setattr(scheduler, "_check_gpus_available", lambda *a: None)
    monkeypatch.setattr("pbench.env.parallel.assert_spawnable_interpreter", lambda: None)
    monkeypatch.setattr("pbench.env.processes.run_spawn_jobs",
                        lambda worker, jobs, **kwargs: [worker(job) for job in jobs])
    ping = {}
    monkeypatch.setattr("pbench.harnesses.common.model_client.call_llm", lambda **kw: ping.update(kw))
    assert scheduler.preflight(dump_config(template), runtime, "test-key") == []
    model = scheduler._ping_model_settings(template, runtime_config=runtime)
    agent = create_agent(AgentConfig(method="pbench_baseline_harness", settings={"model": {**model, "api_key": "test-key"}}))
    request = {}
    agent._llm = lambda **kw: request.update(kw)
    agent.last_request = {"user_prompt": "test"}
    agent._request([], [])
    # Output schema describes each call's payload: ping uses {ok}, while the
    # agent uses the action contract. Model and transport policies stay equal.
    for key in ping.keys() - {"system_prompt", "user_prompt", "output_schema"}:
        assert ping[key] == request.get(key), key
    assert set(ping['output_schema']['properties']) == {'ok'}
    assert 'actions' in request['output_schema']['properties']
    assert agent.proxy_url == (None if proxy == "omitted" else proxy)
    assert ping['refusal_retry'] == {'version': 1, 'delays_seconds': [1, 2],
                                     'jitter_seconds': 0.25, 'max_run_retries': 3}


def test_direct_client_does_not_inherit_machine_proxy_environment(monkeypatch):
    import httpx
    import openai
    from pbench.harnesses.common import model_client
    captured = {}
    monkeypatch.setenv("HTTPS_PROXY", "http://unexpected-proxy:8888")
    monkeypatch.setattr(httpx, "Client", lambda **kw: captured.update(kw))
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: object())
    monkeypatch.setattr(model_client, "_CLIENT_CACHE", {})
    model_client._shared_client("key", "https://example.test/v1", None, 10)
    assert captured["proxy"] is None and captured["trust_env"] is False


def test_null_endpoint_cannot_defer_frozen_routing_to_machine_environment(monkeypatch):
    from pbench.harnesses.common.model_client import DEFAULT_VLM_BASE_URL
    from pbench.harnesses.common.model_settings import resolve_model_settings
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unexpected-endpoint.test/v1")
    assert resolve_model_settings({"base_url": None})["base_url"] == DEFAULT_VLM_BASE_URL
