from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _probe_import(module: str) -> dict[str, object]:
    script = (
        "import json, sys; "
        f"import {module}; "
        "print(json.dumps({"
        "'fm': any(name.startswith('pbench.methods.BC') for name in sys.modules),"
        "'idm': any(name.startswith('pbench.methods.IDM') for name in sys.modules),"
        "'torch': 'torch' in sys.modules"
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


def test_basic_public_imports_do_not_load_training_methods_or_torch():
    for module in ("pbench", "pbench.control", "pbench.maps"):
        loaded = _probe_import(module)
        assert loaded == {"fm": False, "idm": False, "torch": False}


def test_eval_public_import_does_not_require_training_stack():
    loaded = _probe_import("pbench.eval")
    assert loaded == {"fm": False, "idm": False, "torch": False}
