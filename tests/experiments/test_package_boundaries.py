"""Imports and configuration hooks preserve the reusable package boundaries."""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from pbench.env.benchmark.observation import ObservationConfig
from pbench.experiments.run_config import EnvironmentConfig, ExperimentConfig, RunLoopConfig
from pbench.harnesses.base import HarnessConfig


def _probe(code):
    subprocess.run(
        [sys.executable, "-c", code], check=True,
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True,
    )


def test_offline_evaluation_imports_without_environment_or_harnesses():
    _probe('''
import importlib.abc
import sys

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('pbench.env', 'pbench.harnesses')):
            raise AssertionError(f'offline evaluation imported {fullname}')

sys.meta_path.insert(0, Blocker())
from pbench.eval import evaluate_run, summarize_evaluations
from pbench.eval.session_loader import session_record_from_payload
''')


def test_generic_experiment_config_does_not_import_default_harness():
    _probe('''
import importlib.abc
from pathlib import Path
import sys

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith('pbench.harnesses.pbench_baseline_harness'):
            raise AssertionError(f'generic configuration imported {fullname}')

sys.meta_path.insert(0, Blocker())
from pbench.experiments.run_config import EnvironmentConfig, ExperimentConfig, RunLoopConfig
from pbench.harnesses.base import HarnessConfig
config = ExperimentConfig(
    runtime_config=Path('runtime.yaml'),
    environment=EnvironmentConfig(map_yaml=Path('map.yaml')),
    agent=HarnessConfig(method='injected_callable'),
    run=RunLoopConfig(time_limit_seconds=37),
)
assert config.agent.settings['time_limit_seconds'] == 37
assert 'prompt_policy' not in config.agent.settings
''')


def test_selected_harness_owns_derivation_for_construction_and_replace(tmp_path, monkeypatch):
    from pbench.harnesses import registry

    received = []

    def configure(config, *, observation, input_settings=None):
        received.append((config.method, observation.perception))
        return replace(config, settings={**config.settings, "own_policy": observation.perception})

    monkeypatch.setattr(
        registry, "harness_module",
        lambda method, **kwargs: SimpleNamespace(configure_harness=configure),
    )
    config = ExperimentConfig(
        runtime_config=tmp_path / "runtime.yaml",
        environment=EnvironmentConfig(
            map_yaml=tmp_path / "map.yaml", observation=ObservationConfig(perception=False),
        ),
        agent=HarnessConfig(method="custom_strategy"), run=RunLoopConfig(),
    )
    updated = replace(config, environment=replace(
        config.environment, observation=replace(config.environment.observation, perception=True),
    ))
    assert received == [("custom_strategy", False), ("custom_strategy", True)]
    assert config.agent.settings["own_policy"] is False
    assert updated.agent.settings["own_policy"] is True
