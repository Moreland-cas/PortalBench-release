"""Public entry points attach to existing Steam games and keep random checks offline."""
from pathlib import Path

import pytest
import yaml

from pbench.experiments.run_config import load_experiment_config
from pbench.experiments.runtime_factory import create_runtime


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("platform,backend", [("windows", "windows"), ("linux", "x11")])
def test_random_desktop_check_is_short_and_does_not_request_a_model(platform, backend):
    config = load_experiment_config(ROOT / f"pbench/configs/examples/desktop_smoke_{platform}.yaml")
    runtime = yaml.safe_load(config.runtime_config.read_text())["runtime"]
    assert runtime["launch_game"] is False
    assert runtime["display_backend"] == backend
    assert runtime["portal_netconport"] == 2000
    assert runtime["use_speedhack"] is False
    assert config.agent.settings["model"]["random"] is True
    assert config.run.max_interactions == 3
    assert config.run.time_limit_seconds == 30
    assert config.run.output_layout == "unique"
    assert config.environment.map_yaml.is_file()


@pytest.mark.parametrize("example", ["native_test.yaml", "native_test_windows.yaml", "native_test_linux_desktop.yaml"])
def test_model_examples_also_attach_without_launching_new_games(example, monkeypatch):
    config = load_experiment_config(ROOT / "pbench/configs/examples" / example)
    seen = []
    sentinel = object()

    def runtime_factory(runtime):
        seen.append(runtime)
        return sentinel

    monkeypatch.setattr("pbench.env.runtime.PortalRuntime", runtime_factory)
    monkeypatch.setattr("pbench.env.parallel.reserve_parallel_slots",
                        lambda *args, **kwargs: pytest.fail("desktop attachment must not reserve new game displays"))
    assert create_runtime(config, dynamic_resources=True) is sentinel
    assert seen[0].launch_game is False
    assert seen[0].use_speedhack is False
