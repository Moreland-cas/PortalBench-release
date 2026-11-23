from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CORE_RUNTIME_MODULES = (
    "pbench.env.console",
    "pbench.env.window",
    "pbench.env.runtime",
    "pbench.env.benchmark.observation",
    "pbench.env.benchmark.record",
    "pbench.env.benchmark.lifecycle",
    "pbench.env.benchmark.environment",
    "pbench.env.platform",
    "pbench.env.platform",
)


def probe_import(module: str) -> dict[str, bool]:
    script = (
        "import json, sys; "
        f"import {module}; "
        "print(json.dumps({"
        "'action': any(n.startswith('pbench.action') for n in sys.modules),"
        "'training': any(n.startswith('pbench.methods') for n in sys.modules),"
        "'parallel_runtime': 'pbench.env.parallel' in sys.modules,"
        "'torch': 'torch' in sys.modules,"
        "'cv2': 'cv2' in sys.modules,"
        "'gym': 'gym' in sys.modules or 'gymnasium' in sys.modules,"
        "'stable_baselines3': 'stable_baselines3' in sys.modules,"
        "'omegaconf': 'omegaconf' in sys.modules"
        "}))"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout.strip())


def test_core_runtime_imports_do_not_load_optional_or_training_stacks():
    expected = {
        "action": False,
        "training": False,
        "parallel_runtime": False,
        "torch": False,
        "cv2": False,
        "gym": False,
        "stable_baselines3": False,
        "omegaconf": False,
    }
    for module in CORE_RUNTIME_MODULES:
        assert probe_import(module) == expected, module


def test_parallel_runtime_import_is_training_framework_independent():
    loaded = probe_import("pbench.env.parallel")
    assert loaded == {
        "action": False,
        "training": False,
        "parallel_runtime": True,
        "torch": False,
        "cv2": False,
        "gym": False,
        "stable_baselines3": False,
        "omegaconf": False,
    }
