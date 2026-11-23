"""Optional helpers for running isolated Portal benchmark jobs in parallel.

This module is deliberately training-framework independent. It allocates a
unique Xvfb display, netconsole port, and optional viewer port for each Portal
process, and produces factories for the single supported ``PortalRuntime``.
Core runtime and session modules do not import this module.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence, TypeVar

from pbench.env.runtime import PortalRuntime
from pbench.io.locking import file_lock


def _resource_lock_path(kind: str, number: int):
    root = Path(tempfile.gettempdir()) if os.name == "nt" else Path("/tmp")
    return root / "pbench-resources" / f"{kind}-{number}.lock"


def _resource_available(kind: str, number: int) -> bool:
    with file_lock(_resource_lock_path(kind, number)) as acquired:
        return acquired


def assert_spawnable_interpreter(executable: str | None = None) -> None:
    """Fail fast when spawn-based workers cannot even start.

    A Python launched as a direct child of an AppImage-embedded shell with
    ``LD_LIBRARY_PATH`` set resolves ``sys.executable`` to the (possibly
    uninstalled) AppImage itself; every spawn worker then dies on exec with
    ENOENT and the parent only sees a misleading BrokenPipeError.
    """
    interpreter = executable if executable is not None else sys.executable
    if interpreter and not os.path.exists(interpreter):
        raise RuntimeError(
            "sys.executable does not exist, so spawn-based workers cannot "
            f"start:\n  sys.executable = {interpreter}\n"
            "This happens when Python is launched as a direct child of an "
            "AppImage-embedded shell with LD_LIBRARY_PATH set. Relaunch from "
            "a clean environment, e.g.:\n"
            "  env -u LD_LIBRARY_PATH python -m <module> ..."
        )


def _find_free_port(start_port: int) -> int:
    port = int(start_port)
    if not 1 <= port <= 65535:
        raise ValueError("port base must be in 1..65535")
    while port <= 65535:
        if not _resource_available("tcp", port):
            port += 1
            continue
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                port += 1
                continue
            return port
    raise RuntimeError("no free TCP port remains above the requested base")


def find_free_ports(start_port: int = 50000, n: int = 1) -> list[int]:
    """Return ``n`` distinct currently bindable TCP ports."""
    ports = []
    next_port = int(start_port)
    while len(ports) < int(n):
        port = _find_free_port(next_port)
        ports.append(port)
        next_port = port + 1
    return ports


def _find_free_xvfb_display(start_display: int) -> int:
    if os.name == "nt":
        raise RuntimeError("Xvfb display allocation is supported only on Unix")
    display = int(start_display)
    if display < 0:
        raise ValueError("display base must be non-negative")
    while True:
        if not _resource_available("display", display) or os.path.exists(f"/tmp/.X{display}-lock"):
            display += 1
            continue
        try:
            result = subprocess.run(
                ["xdpyinfo", "-display", f":{display}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        except FileNotFoundError:
            return display
        if result.returncode != 0:
            return display
        display += 1


def find_free_xvfb_displays(
    start_display: int = 100,
    n: int = 1,
) -> list[int]:
    """Return ``n`` distinct apparently unused X11 display numbers."""
    displays = []
    next_display = int(start_display)
    while len(displays) < int(n):
        display = _find_free_xvfb_display(next_display)
        displays.append(display)
        next_display = display + 1
    return displays


@dataclass(frozen=True, slots=True)
class ParallelPortalSlot:
    """Resources assigned to one isolated Portal runtime process."""

    rank: int
    xvfb_display_id: int
    portal_netconport: int
    vnc_server_port: int
    enable_vnc_server: bool = False
    seed: int = 0
    # GPU index this lane's game should render on, when the caller requested
    # placement (``allocate_parallel_slots(gpu_ids=...)``). ``None`` leaves
    # every GPU visible (the app picks the first enumerated device).
    gpu: int | None = None


@dataclass(frozen=True, slots=True)
class PortalRuntimeFactory:
    """Picklable callable that constructs one configured Portal runtime.

    The factory can be sent to a spawn-based worker when ``runtime_cfg`` and the
    injected ``runtime_factory`` are themselves picklable.
    """

    runtime_cfg: Any
    slot: ParallelPortalSlot
    runtime_factory: Callable[[Any], PortalRuntime] = PortalRuntime

    def __call__(self) -> PortalRuntime:
        cfg = copy.deepcopy(self.runtime_cfg)
        _set_config_value(cfg, "launch_game", True)
        _set_config_value(cfg, "display_backend", "xvfb")
        _set_config_value(cfg, "xvfb_display_id", self.slot.xvfb_display_id)
        _set_config_value(cfg, "portal_netconport", self.slot.portal_netconport)
        _set_config_value(
            cfg,
            "enable_vnc_server",
            self.slot.enable_vnc_server,
        )
        _set_config_value(cfg, "vnc_server_port", self.slot.vnc_server_port)
        if self.slot.gpu is not None:
            _set_config_value(cfg, "gpu", self.slot.gpu)
        return self.runtime_factory(cfg)


def allocate_parallel_slots(
    count: int,
    *,
    start_display: int = 100,
    start_console_port: int = 12000,
    vnc_server_port_base: int = 13000,
    enable_vnc_server: bool = False,
    seed: int = 0,
    gpu_ids: Sequence[int] | None = None,
) -> tuple[ParallelPortalSlot, ...]:
    """Find currently free resources; use reserve_parallel_slots to own them.

    The game's own UDP ports need no allocation: PortalRuntime preloads the
    bind() shim (pbench/env/portshim), so workers whose 10-port scan windows
    (27015/27005/27020/47584) are exhausted fall back to ephemeral ports
    instead of segfaulting in client.so.

    ``gpu_ids`` requests per-lane GPU placement round-robin: lane *i* renders
    on ``gpu_ids[i % len(gpu_ids)]`` (so 10 lanes over ``[0,1,2,3]`` split
    3/3/2/2). Placement is exported to the game's ``start`` script as
    ``PBENCH_GPU``, which isolates the process in a user+mount namespace and
    hides every other ``/dev/nvidiaN``; the runtime verifies launcher support
    and rejects placement failures instead of silently using a default GPU.
    """

    count = int(count)
    if count < 0:
        raise ValueError("count must be non-negative")
    displays = find_free_xvfb_displays(start_display=start_display, n=count)
    console_ports = find_free_ports(start_port=start_console_port, n=count)
    viewer_ports = []
    next_viewer_port = vnc_server_port_base
    while len(viewer_ports) < count:
        candidates = find_free_ports(start_port=next_viewer_port, n=count - len(viewer_ports))
        viewer_ports.extend(port for port in candidates if port not in console_ports)
        next_viewer_port = candidates[-1] + 1
    return tuple(
        ParallelPortalSlot(
            rank=rank,
            xvfb_display_id=displays[rank],
            portal_netconport=console_ports[rank],
            vnc_server_port=viewer_ports[rank],
            enable_vnc_server=enable_vnc_server,
            seed=seed + rank,
            gpu=None if not gpu_ids else int(gpu_ids[rank % len(gpu_ids)]),
        )
        for rank in range(count)
    )


@contextmanager
def reserve_parallel_slots(count: int, **kwargs):
    """Hold lane leases across startup, recycling gaps, and final cleanup."""
    with ExitStack() as leases:
        # Serialize selection and acquisition, not the games themselves.
        with file_lock(_resource_lock_path("allocation", 0), blocking=True) as acquired:
            if not acquired:
                raise RuntimeError("could not acquire the resource allocation lock")
            slots = allocate_parallel_slots(count, **kwargs)
            for slot in slots:
                for kind, number in (("display", slot.xvfb_display_id),
                                     ("tcp", slot.portal_netconport), ("tcp", slot.vnc_server_port)):
                    if not leases.enter_context(file_lock(_resource_lock_path(kind, number))):
                        raise RuntimeError(f"resource reservation changed: {kind} {number}")
        yield slots


def make_runtime(
    runtime_cfg: Any,
    slot: ParallelPortalSlot,
    *,
    runtime_factory: Callable[[Any], PortalRuntime] = PortalRuntime,
) -> PortalRuntimeFactory:
    """Return a picklable factory for one configured Portal runtime."""

    return PortalRuntimeFactory(runtime_cfg, slot, runtime_factory)


Job = TypeVar("Job")
Result = TypeVar("Result")


def run_parallel_jobs(
    worker: Callable[[Job], Result],
    jobs: Iterable[Job],
    *,
    max_workers: int | None = None,
    timeout_s: float | None = None,
) -> list[Result]:
    """Run independent benchmark/evaluation jobs with spawn-based workers.

    ``worker`` must be a top-level picklable callable. A worker that creates a
    ``PortalRuntime`` should close it in ``finally`` so every process releases
    its game, display, console, and input resources deterministically.

    With ``timeout_s`` set, expiration kills active workers (and their Linux
    process groups) before raising TimeoutError. Hard cancellation skips
    worker finally blocks; use the suite scheduler for managed lane recycling.
    """
    assert_spawnable_interpreter()
    from pbench.env.processes import run_spawn_jobs
    return run_spawn_jobs(worker, jobs, max_workers=max_workers, timeout_s=timeout_s)


def _set_config_value(cfg: Any, name: str, value: Any) -> None:
    if isinstance(cfg, dict):
        cfg[name] = value
    else:
        setattr(cfg, name, value)


__all__ = [
    "ParallelPortalSlot",
    "PortalRuntimeFactory",
    "allocate_parallel_slots",
    "reserve_parallel_slots",
    "assert_spawnable_interpreter",
    "find_free_ports",
    "find_free_xvfb_displays",
    "make_runtime",
    "run_parallel_jobs",
]
