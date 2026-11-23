"""Explicit per-directory harness discovery."""
from importlib import import_module
from pathlib import Path


def harness_module(method: str, *, required: bool = True):
    if not method or any(c in method for c in "/\\."):
        raise ValueError("agent.method must be a plain directory name")
    if not (Path(__file__).parent / method / "agent.py").is_file():
        if required:
            raise ValueError(f"unknown harness: {method}")
        return None
    return import_module(f"pbench.harnesses.{method}.agent")


def create_harness(config):
    return harness_module(config.method).create_harness(config)


def configure_harness(config, *, observation, input_settings=None):
    """Let the selected harness validate and derive its implementation settings.

    Input settings adapt historical YAML placement at the loading boundary.
    Harnesses without a configuration hook receive only the common settings.
    """
    # Programmatic runs may inject an unregistered callable. YAML loading and
    # factory creation still require a registered implementation.
    hook = getattr(harness_module(config.method, required=False), "configure_harness", None)
    if hook is not None:
        return hook(config, observation=observation, input_settings=input_settings)
    if input_settings and any(input_settings.values()):
        raise ValueError(
            "agent_input.memory is a legacy default-harness setting; "
            "use agent.settings for another harness"
        )
    return config
