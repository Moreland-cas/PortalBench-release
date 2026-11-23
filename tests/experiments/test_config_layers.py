"""Tests for the layered configuration: profile, strict loader, sampling."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from pbench.experiments.run_config import load_experiment_config
from pbench.harnesses.pbench_baseline_harness.decision import create_agent
from pbench.experiments.provenance import save_manifest
from pbench.control.actions.catalog import MAX_ROUND_SECONDS
from pbench.control.common.types import ControlConfig
from pbench.control.controller.world_queries import POSE_QUERY_ATTEMPTS
from pbench.control.perception.protocol import PERCEPTION_MAX_DISTANCE
from pbench.control.perception.rendering import ANNOTATION_REFERENCE_HEIGHT
from pbench.control.timed_input.sequence import MAX_SEQUENCE_SECONDS
from pbench.profile import (
    PROFILE_PATH,
    profile_identity,
    profile_section,
)
from pbench.env.settings import _GAME_CVARS


# --------------------------------------------------------------------- profile


def test_profile_identity_reports_version_without_hash():
    identity = profile_identity()
    assert identity["version"] == 18
    assert identity == {"version": 18}


def test_profile_control_section_mirrors_control_config_fields():
    section = profile_section("control")
    assert set(section) == {field.name for field in fields(ControlConfig)}


def test_profile_values_reproduce_the_historical_literals():
    # The float-exact sentinels: any drift here changes mouse/aim semantics.
    control = ControlConfig()
    assert control.mouse_degrees_per_unit == 3.0 * 0.022
    assert control.image_aspect_ratio == 16.0 / 9.0
    assert control.image_horizontal_fov_deg == 106.26020470831196
    assert MAX_ROUND_SECONDS == 15.0
    assert MAX_SEQUENCE_SECONDS == 10.0
    assert POSE_QUERY_ATTEMPTS == ((1.0, 0.0), (2.0, 0.5), (3.0, 1.0))
    assert PERCEPTION_MAX_DISTANCE == 4096.0
    assert ANNOTATION_REFERENCE_HEIGHT == 480


def test_profile_cvars_reproduce_the_historical_command_list():
    historical = [
        "sensitivity 3", "m_yaw 0.022", "m_pitch 0.022", "m_pitch2 0.022",
        "m_customaccel 0", "m_rawinput 1", "fov_desired 90", "default_fov 90",
        "cl_fov 90", "viewmodel_fov 54", "viewmodel_offset_x 0",
        "viewmodel_offset_y 0", "viewmodel_offset_z 0", "hud_quickinfo 0",
        "sv_player_collide_with_laser 0", "sv_autosave 0", "developer 0",
        "con_notifytime 0", "closecaption 0", "gameinstructor_enable 0",
        "sv_cheats 1", "fps_max 60",
    ]
    assert [f"{name} {value}" for name, value in _GAME_CVARS.items()] == historical


def test_profile_declares_engine_capture_resolution():
    image = profile_section("image")
    assert (image["capture_width"], image["capture_height"]) == (852, 480)


def test_profile_section_strict_fields_reject_key_mismatch():
    with pytest.raises(ValueError, match="key mismatch"):
        profile_section("image", fields=frozenset({"model_jpeg_quality"}))


def test_save_manifest_records_profile_identity(tmp_path):
    runtime_yaml = tmp_path / "runtime.yaml"
    runtime_yaml.write_text("runtime: {}\n", encoding="utf-8")
    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text("map_id: test/map\n", encoding="utf-8")
    config_yaml = tmp_path / "experiment.yaml"
    config_yaml.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n  map_yaml: map.yaml\n"
        "agent:\n  method: pbench_baseline_harness\n",
        encoding="utf-8",
    )
    config = load_experiment_config(config_yaml)

    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest_path, config, supervised=False)

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert manifest["benchmark_profile"]["version"] == 18
    assert manifest["benchmark_profile"] == profile_identity()


# --------------------------------------------------------------- strict loader


def _write_experiment(tmp_path, document: str) -> Path:
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(document, encoding="utf-8")
    return path


@pytest.mark.parametrize('policy', [{'type': 'json_object'}, {'type': 'json_schema', 'strict': True}])
def test_response_format_config_reaches_native_wire_schema(tmp_path, policy):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({'agent_model': {'response_format': policy}}))
    config = load_experiment_config(path)
    agent = create_agent(config.agent)
    assert config.agent.settings['model']['response_format'] == policy
    assert agent.request_response_format['type'] == policy['type']
    if policy['type'] == 'json_schema':
        assert agent.request_response_format['json_schema']['strict'] is True


_BASE = (
    "runtime_config: runtime.yaml\n"
    "environment:\n  map_yaml: map.yaml\n"
    "agent:\n  method: pbench_baseline_harness\n"
)


@pytest.mark.parametrize("detail", [None, "low", "high", "auto"])
def test_image_detail_config_reaches_native_request(tmp_path, detail):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({
        "agent_model": {"image_detail": detail}}))
    agent = create_agent(load_experiment_config(path).agent)
    assert agent.image_detail == detail
    captured = {}
    agent._llm = lambda **kwargs: captured.update(kwargs)
    agent.last_request = {"user_prompt": "test"}
    agent._request([{"env_step": 1}], [("data:image/jpeg;base64,test", {})])
    assert captured.get("image_detail") == detail
    assert ("image_detail" in captured) == (detail is not None)


@pytest.mark.parametrize("detail", ["medium", "invalid", 3, ["low"]])
def test_invalid_image_detail_is_rejected(tmp_path, detail):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({
        "agent_model": {"image_detail": detail}}))
    with pytest.raises(ValueError, match="agent_model.image_detail"):
        load_experiment_config(path)


@pytest.mark.parametrize("name, policy, expected", [
    ("anthropic/claude-opus-5.5", None, None),
    ("anthropic/claude-opus-5.5", {"type": "ephemeral"}, {"type": "ephemeral", "ttl": "5m"}),
    ("anthropic/claude-opus-5.5", {"type": "ephemeral", "ttl": "1h"},
     {"type": "ephemeral", "ttl": "1h"}),
    ("qwen/qwen3.8-27b", {"type": "ephemeral", "ttl": "5m"},
     {"type": "ephemeral", "ttl": "5m"}),
])
def test_prompt_cache_config_reaches_native_request(tmp_path, name, policy, expected):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({"agent_model": {
        "name": name, "base_url": "https://openrouter.ai/api/v1", "prompt_cache": policy}}))
    config = load_experiment_config(path)
    assert config.agent.settings["model"]["prompt_cache"] == expected
    agent = create_agent(config.agent)
    captured = {}
    agent._llm = lambda **kwargs: captured.update(kwargs)
    agent.last_request = {"user_prompt": "test"}
    agent._request([], [])
    assert captured.get("prompt_cache") == expected
    assert ("prompt_cache" in captured) == (policy is not None)


@pytest.mark.parametrize("policy", [
    True, "ephemeral", {}, {"enabled": True}, {"type": "permanent"},
    {"type": "ephemeral", "ttl": "12h"}, {"type": "ephemeral", "ttl": None},
    {"type": "ephemeral", "typo": 1}, {"type": "ephemeral", "ttl": "1h"},
])
def test_invalid_prompt_cache_is_rejected_before_run(tmp_path, policy):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({"agent_model": {
        "name": "qwen/qwen3.8-27b", "base_url": "https://openrouter.ai/api/v1",
        "prompt_cache": policy}}))
    with pytest.raises(ValueError, match="agent_model.prompt_cache"):
        load_experiment_config(path)


def test_strict_loader_rejects_unknown_run_key(tmp_path):
    path = _write_experiment(tmp_path, _BASE + "run:\n  time_limit_secondz: 300\n")
    with pytest.raises(ValueError, match=r"unknown key\(s\) in run: \['time_limit_secondz'\]"):
        load_experiment_config(path)


def test_strict_loader_rejects_unknown_environment_key(tmp_path):
    path = _write_experiment(
        tmp_path,
        "runtime_config: runtime.yaml\n"
        "environment:\n  map_yaml: map.yaml\n  setup_player_deat: true\n"
        "agent:\n  method: pbench_baseline_harness\n",
    )
    with pytest.raises(ValueError, match=r"unknown key\(s\) in environment"):
        load_experiment_config(path)


def test_strict_loader_rejects_unknown_observation_key(tmp_path):
    path = _write_experiment(
        tmp_path,
        _BASE + "environment2: 0\n",
    )
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    del parsed["environment2"]
    parsed["agent_input"] = {"semantic_inf": True}
    path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
    with pytest.raises(ValueError, match=r"unknown key\(s\) in agent_input"):
        load_experiment_config(path)


@pytest.mark.parametrize("value", [True, False])
def test_strict_loader_rejects_removed_manual_switch(tmp_path, value):
    path = _write_experiment(tmp_path, _BASE)
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    parsed["agent_input"] = {"include_manual": value}
    path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
    with pytest.raises(ValueError, match=r"unknown key\(s\) in agent_input.*include_manual"):
        load_experiment_config(path)


def test_strict_loader_rejects_unknown_memory_and_model_keys(tmp_path):
    path = _write_experiment(tmp_path, _BASE)
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    parsed["agent_input"] = {"memory": {"enabled": True, "max_char": 5}}
    path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
    with pytest.raises(ValueError, match=r"agent_input.memory"):
        load_experiment_config(path)

    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    parsed["agent_input"] = {}
    parsed["agent_model"] = {"name": "m", "temperatur": 0}
    path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
    with pytest.raises(ValueError, match=r"agent_model"):
        load_experiment_config(path)


def test_strict_loader_rejects_unknown_top_level_key(tmp_path):
    path = _write_experiment(tmp_path, _BASE + "enviroment: {}\n")
    with pytest.raises(ValueError, match=r"unknown key\(s\) in experiment yaml"):
        load_experiment_config(path)


@pytest.mark.parametrize(
    "template_name",
    [
        "main",
        "layout",
        "solution",
        "solution_ego",
    ],
)
def test_strict_loader_accepts_the_shipped_suite_templates(tmp_path, template_name):
    from pbench.experiments.batch_config import dump_config, load_batch_snapshot, render_batch_config

    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    from pbench.experiments.composition import compose
    template = compose(template_name, "pbench_baseline_harness", "openai_6_1_sol_xhigh")[0]
    config = render_batch_config(
        template,
        runtime_config=tmp_path / "runtime.yaml",
        map_yaml=tmp_path / "map.yaml",
        time_limit=300,
        max_model_calls=300,
        output_dir=tmp_path / "results",
    )
    path = tmp_path / "rendered.yaml"
    path.write_text(dump_config(config), encoding="utf-8")
    loaded = load_experiment_config(path)
    assert loaded.environment.observation.obs_image_size == (852, 480)
    assert loaded.environment.map_load_timeout_seconds == 60.0
    assert loaded.environment.init_timeout_seconds == 60.0


def test_obs_image_size_defaults_and_explicit_null(tmp_path):
    # Absent -> native dimensions; explicit null -> preserve incoming capture.
    path = _write_experiment(tmp_path, _BASE)
    observation = load_experiment_config(path).environment.observation
    assert observation.obs_image_size == (852, 480)
    from pbench.harnesses.pbench_baseline_harness.policy import PromptPolicy
    from pbench.harnesses.pbench_baseline_harness.prompts import build_observation_protocol
    assert PromptPolicy().obs_image_size == (852, 480)
    assert "image_size=[852,480]" in build_observation_protocol()

    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    parsed["agent_input"] = {"obs_image_size": None}
    path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
    observation = load_experiment_config(path).environment.observation
    assert observation.obs_image_size is None


def test_layout_3d_requires_perception_and_stable_object_ids(tmp_path):
    def _observation(extra: dict) -> object:
        path = _write_experiment(tmp_path, _BASE)
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
        parsed["agent_input"] = extra
        path.write_text(yaml.safe_dump(parsed), encoding="utf-8")
        return load_experiment_config(path).environment.observation

    with pytest.raises(ValueError, match="layout_3d requires perception"):
        _observation({"layout_3d": True})
    observation = _observation(
        {"layout_3d": True, "perception": True})
    assert observation.layout_3d is True
    assert observation.stable_object_ids is True


# -------------------------------------------------------------------- sampling


def _write_model_experiment(tmp_path, model_lines: str) -> object:
    (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
    (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
    path = tmp_path / "experiment.yaml"
    path.write_text(
        "runtime_config: runtime.yaml\n"
        "environment:\n  map_yaml: map.yaml\n"
        "agent:\n  method: pbench_baseline_harness\nagent_model:\n"
        f"{model_lines}",
        encoding="utf-8",
    )
    return create_agent(load_experiment_config(path).agent)


def test_create_agent_defaults_temperature_to_deterministic_zero(tmp_path):
    agent = _write_model_experiment(tmp_path, "      name: m\n")
    assert agent.temperature == 0.0
    assert agent.max_tokens is None


def test_create_agent_reads_explicit_temperature_and_max_tokens(tmp_path):
    agent = _write_model_experiment(
        tmp_path, "      name: m\n      temperature: 0\n      max_tokens: 512\n"
    )
    assert agent.temperature == 0.0
    assert agent.max_tokens == 512


def test_create_agent_explicit_null_temperature_opts_out(tmp_path):
    agent = _write_model_experiment(
        tmp_path, "      name: m\n      temperature: null\n"
    )
    assert agent.temperature is None


class _CapturingClient:
    """Fake OpenAI client recording the request kwargs of each call."""

    def __init__(self, content='{"ok": true}'):
        self.requests = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )
        self._content = content

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        from tests.support.model_stream import completion
        return completion(self._content)


def _call_with_client(monkeypatch, client, **kwargs):
    from pbench.harnesses.common import model_client as utils

    monkeypatch.setattr(utils, "_shared_client", lambda *a, **kw: client)
    return utils.call_llm(
        "test-model", "system", "user",
        api_key="test-key", base_url="https://api.test/v1",
        proxy_url=None, **kwargs,
    )


def test_call_llm_sends_temperature_zero_by_default(monkeypatch):
    client = _CapturingClient()
    result = _call_with_client(monkeypatch, client)
    assert result == {"ok": True}
    assert client.requests[0]["temperature"] == 0.0
    assert "max_tokens" not in client.requests[0]


def test_call_llm_omits_temperature_on_explicit_opt_out(monkeypatch):
    client = _CapturingClient()
    _call_with_client(monkeypatch, client, temperature=None)
    assert "temperature" not in client.requests[0]


def test_call_llm_sends_max_tokens_when_set(monkeypatch):
    client = _CapturingClient()
    _call_with_client(monkeypatch, client, max_tokens=512)
    assert client.requests[0]["max_tokens"] == 512
    assert client.requests[0]["temperature"] == 0.0


def test_call_llm_audit_event_carries_sampling_settings(monkeypatch):
    from pbench.harnesses.common import model_client as utils
    from pbench.harnesses.common.trace import record_model_calls

    client = _CapturingClient()
    monkeypatch.setattr(utils, "_shared_client", lambda *a, **kw: client)
    events = []
    with record_model_calls(events.append):
        utils.call_llm(
            "test-model", "system", "user",
            api_key="test-key", base_url="https://api.test/v1",
            proxy_url=None, max_tokens=512,
        )
    assert events[0]["request"]["max_tokens"] == 512
    assert events[0]["request"]["temperature"] == 0.0


def test_openrouter_uses_unified_reasoning_routes_and_flattened_audit(monkeypatch):
    from pbench.harnesses.common import model_client
    from pbench.harnesses.common.trace import record_model_calls

    client = _CapturingClient()
    monkeypatch.setattr(model_client, "_shared_client", lambda *a, **kw: client)
    events = []
    routing = {"require_parameters": True, "allow_fallbacks": False}
    with record_model_calls(events.append):
        model_client.call_llm("openai/gpt-6.1-sol", "system", "user", base_url="https://openrouter.ai/api/v1",
                              api_key="test", proxy_url=None, reasoning_effort="max", temperature=None, provider=routing)
    request = client.requests[0]
    assert request["extra_body"] == {"reasoning": {"effort": "max"}, "provider": routing}
    assert "temperature" not in request and "reasoning_effort" not in request
    assert events[0]["request"]["reasoning"] == {"effort": "max"}
    assert events[0]["request"]["provider"] == routing
    assert "extra_body" not in events[0]["request"]
    assert events[1]["model"] == "test-model"



def test_sampling_yaml_reaches_agent_and_openrouter_wire(tmp_path, monkeypatch):
    from pbench.harnesses.common import model_client
    from pbench.harnesses.common.trace import record_model_calls
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({"agent_model": {
        "name": "qwen/qwen3.8-27b", "base_url": "https://openrouter.ai/api/v1",
        "temperature": 1.0, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0,
        "reasoning_effort": "xhigh", "image_detail": "low"}}))
    agent = create_agent(load_experiment_config(path).agent)
    client = _CapturingClient()
    monkeypatch.setattr(model_client, "_shared_client", lambda *args, **kwargs: client)
    agent.api_key = "test"
    agent.last_request = {"user_prompt": "test"}
    events = []
    with record_model_calls(events.append):
        agent._request([{"env_step": 1}], [("data:image/jpeg;base64,test", {})])
    request = client.requests[0]
    assert request["top_p"] == 0.95 and request["presence_penalty"] == 0.0
    assert request["extra_body"]["top_k"] == 20
    assert request["extra_body"]["reasoning"] == {"effort": "xhigh"}
    assert request["messages"][1]["content"][-1]["image_url"]["detail"] == "low"
    assert events[0]["request"]["top_k"] == 20


@pytest.mark.parametrize("key,value", [("top_p", 1.1), ("top_p", float("nan")),
    ("top_k", 1.5), ("top_k", True), ("top_k", -1), ("presence_penalty", 3)])
def test_invalid_sampling_config_rejected(tmp_path, key, value):
    path = _write_experiment(tmp_path, _BASE + yaml.safe_dump({"agent_model": {key: value}}))
    with pytest.raises(ValueError, match="agent_model." + key):
        load_experiment_config(path)


def test_unset_sampling_is_omitted_and_top_k_requires_openrouter(monkeypatch):
    client = _CapturingClient()
    _call_with_client(monkeypatch, client)
    assert all(k not in client.requests[0] for k in ("top_p", "top_k", "presence_penalty"))
    with pytest.raises(ValueError, match="top_k requires"):
        _call_with_client(monkeypatch, client, top_k=20)
