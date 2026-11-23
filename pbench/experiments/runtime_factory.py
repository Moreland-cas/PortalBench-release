"""Runtime construction for baseline agents and experiment services."""

from __future__ import annotations

from pathlib import Path
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any

import yaml

from pbench.experiments.run_config import ExperimentConfig
from pbench.paths import resolve_game_folder


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        payload = yaml.safe_load(stream)
    if not isinstance(payload, dict):
        raise TypeError(f"configuration root must be a mapping: {path}")
    return payload


def to_namespace(value: Any) -> Any:
    if isinstance(value, dict):
        return SimpleNamespace(**{key: to_namespace(item) for key, item in value.items()})
    if isinstance(value, list):
        return [to_namespace(item) for item in value]
    return value


def create_runtime(config: ExperimentConfig, *, dynamic_resources: bool = False):
    """Construct the game runtime described by the experiment's YAML.

    With ``dynamic_resources``, xvfb runs pick a free display and netconsole
    port per invocation: leftover game/Xvfb processes from an abnormally
    ended previous run poison any fixed display/port pair.
    """
    from pbench.env.runtime import PortalRuntime

    loaded = load_yaml_mapping(Path(config.runtime_config))
    runtime_config = dict(loaded.get("runtime", loaded))
    if runtime_config.get("game_folder"):
        runtime_config["game_folder"] = resolve_game_folder(
            runtime_config["game_folder"], config_path=config.runtime_config
        )
    backend = str(runtime_config.get("display_backend", "xvfb")).lower()
    if not dynamic_resources or backend != "xvfb":
        return PortalRuntime(to_namespace(runtime_config))
    reservation = ExitStack()
    try:
        from pbench.env.parallel import reserve_parallel_slots
        slot = reservation.enter_context(reserve_parallel_slots(1))[0]
        runtime_config = dict(runtime_config)
        runtime_config["xvfb_display_id"] = slot.xvfb_display_id
        runtime_config["portal_netconport"] = slot.portal_netconport
        runtime_config["vnc_server_port"] = slot.vnc_server_port
        runtime = PortalRuntime(to_namespace(runtime_config))
        runtime._resource_reservation = reservation
        return runtime
    except BaseException:
        reservation.close()
        raise


__all__ = ["create_runtime", "load_yaml_mapping", "to_namespace"]
