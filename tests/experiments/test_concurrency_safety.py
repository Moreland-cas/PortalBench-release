"""Regression coverage for ownership, cancellation, and managed startup."""
import multiprocessing as mp
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

import psutil
import pytest
import yaml

from pbench.env import parallel
from pbench.env.launch_checks import check_gpu_placement, validate_port_shim
from pbench.experiments import batch, scheduler
from pbench.experiments.registry import data_dir_for
from pbench.io import atomic_write_json, load_json
from pbench.io.locking import file_lock


def _hold_file_lock(path, ready):
    with file_lock(path) as acquired:
        assert acquired
        ready.set()
        time.sleep(60)


def test_file_lock_is_exclusive_and_released_when_owner_dies(tmp_path):
    ctx = mp.get_context("spawn")
    path = tmp_path / "owner.lock"
    ready = ctx.Event()
    proc = ctx.Process(target=_hold_file_lock, args=(path, ready))
    proc.start()
    try:
        assert ready.wait(10)
        with file_lock(path) as acquired:
            assert not acquired
    finally:
        proc.kill()
        proc.join(5)
    assert not proc.is_alive()
    with file_lock(path) as acquired:
        assert acquired
    assert path.exists()  # Stable inode; cleanup must never unlink it.


def test_stale_batch_takeover_is_serialized(tmp_path, monkeypatch):
    previous = {"host": socket.gethostname(), "pid": os.getpid(),
                "process_started": psutil.Process().create_time() - 100, "workers": []}
    atomic_write_json(tmp_path / "active.json", previous)
    archiving = threading.Event()
    release = threading.Event()
    errors = []
    original = batch.atomic_write_json

    def save(path, payload):
        if Path(path).name.startswith("stale-owner-"):
            archiving.set()
            assert release.wait(5)
        original(path, payload)

    monkeypatch.setattr(batch, "atomic_write_json", save)

    def first():
        try:
            with batch.batch_lock(tmp_path, confirm_stopped=False):
                pass
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=first)
    thread.start()
    try:
        assert archiving.wait(5)
        with pytest.raises(ValueError, match="already running"):
            with batch.batch_lock(tmp_path, confirm_stopped=False):
                pytest.fail("second owner entered during stale takeover")
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and not errors
    assert len(list(tmp_path.glob("stale-owner-*.json"))) == 1
    assert not (tmp_path / "active.json").exists()


def test_batch_cleanup_does_not_remove_someone_elses_owner(tmp_path):
    replacement = {"host": "different-owner"}
    with batch.batch_lock(tmp_path, confirm_stopped=False):
        atomic_write_json(tmp_path / "active.json", replacement)
    assert load_json(tmp_path / "active.json") == replacement


def _configure_resource_probes(root):
    # X11 is unavailable on Windows; exercise real TCP and OS locks while
    # replacing only the external X11 discovery operation.
    parallel._resource_lock_path = lambda kind, number: Path(root) / f"{kind}-{number}.lock"

    def display(start):
        while not parallel._resource_available("display", start):
            start += 1
        return start
    parallel._find_free_xvfb_display = display


def _reserve_in_child(root, kwargs, sender, release):
    _configure_resource_probes(root)
    with parallel.reserve_parallel_slots(1, **kwargs) as slots:
        slot = slots[0]
        sender.send((slot.xvfb_display_id, slot.portal_netconport, slot.vnc_server_port))
        assert release.wait(10)
    sender.close()


def test_lane_reservations_survive_idle_gaps_across_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(parallel, "_resource_lock_path",
                        lambda kind, number: tmp_path / f"{kind}-{number}.lock")

    def display(start):
        while not parallel._resource_available("display", start):
            start += 1
        return start
    monkeypatch.setattr(parallel, "_find_free_xvfb_display", display)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        base = probe.getsockname()[1]
    kwargs = dict(start_display=250, start_console_port=base, vnc_server_port_base=base)
    ctx = mp.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    release = ctx.Event()
    with parallel.reserve_parallel_slots(1, **kwargs) as slots:
        first = slots[0]
        proc = ctx.Process(target=_reserve_in_child, args=(str(tmp_path), kwargs, sender, release))
        proc.start()
        sender.close()
        try:
            assert receiver.poll(10)
            second = receiver.recv()
            assert second[0] != first.xvfb_display_id
            assert not {first.portal_netconport, first.vnc_server_port} & set(second[1:])
        finally:
            release.set()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join(5)
            receiver.close()
        assert proc.exitcode == 0
    with parallel.reserve_parallel_slots(1, **kwargs) as slots:
        assert slots[0] == first  # Released leases become reusable.


def test_partial_lane_reservation_is_rolled_back(tmp_path, monkeypatch):
    monkeypatch.setattr(parallel, "_resource_lock_path",
                        lambda kind, number: tmp_path / f"{kind}-{number}.lock")
    slot = parallel.ParallelPortalSlot(0, 100, 12000, 13000)
    monkeypatch.setattr(parallel, "allocate_parallel_slots", lambda *a, **k: (slot,))
    with file_lock(tmp_path / "tcp-13000.lock"):
        with pytest.raises(RuntimeError, match="reservation changed"):
            with parallel.reserve_parallel_slots(1):
                pass
        with file_lock(tmp_path / "display-100.lock") as acquired:
            assert acquired
        with file_lock(tmp_path / "tcp-12000.lock") as acquired:
            assert acquired


@pytest.mark.parametrize("error,status", [(FileNotFoundError("missing start"), "setup_error"),
                                          (PermissionError("cannot execute start"), "setup_error"),
                                          (TimeoutError("console startup timed out"), "worker_error")])
def test_runtime_failures_preserve_shared_vs_transient_classification(monkeypatch, error, status):
    monkeypatch.setattr("pbench.experiments.run_config.load_experiment_config",
                        lambda path: SimpleNamespace(runtime_config="unused.yaml"))
    monkeypatch.setattr("pbench.experiments.runtime_factory.load_yaml_mapping", lambda path: {"runtime": {}})
    def factory(*args):
        def start():
            raise error
        return start
    monkeypatch.setattr(parallel, "make_runtime", factory)
    entry = scheduler._run_job(scheduler.SuiteJob("a.yaml", "a", 0, 100, 12000, 13000))
    assert entry["status"] == status
    assert entry["failure_phase"] == "runtime"


@pytest.mark.parametrize("content,enabled", [(None, True), (b"not an ELF library", True),
                                             (b"\x7fELF\x02", True), (b"\x7fELF\x01", False)])
def test_parallel_precheck_rejects_missing_wrong_or_disabled_shim(tmp_path, monkeypatch, content, enabled):
    shim = tmp_path / "libportshim.so"
    if content is not None:
        shim.write_bytes(content)
    monkeypatch.setattr("pbench.env.runtime._port_shim_path", lambda: shim)
    monkeypatch.setenv("PBENCH_PORT_SHIM", "1" if enabled else "0")
    with pytest.raises(ValueError, match="build.sh"):
        validate_port_shim()


def test_parallel_precheck_accepts_32bit_shim(tmp_path, monkeypatch):
    shim = tmp_path / "libportshim.so"
    shim.write_bytes(b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x03\0\x03\0")
    monkeypatch.setattr("pbench.env.runtime._port_shim_path", lambda: shim)
    monkeypatch.delenv("PBENCH_PORT_SHIM", raising=False)
    validate_port_shim()


def _launcher(tmp_path):
    start = tmp_path / "start"
    start.write_text("#!/bin/sh\n# PBENCH_GPU_PLACEMENT_V1\nexit 0\n")
    start.chmod(0o755)
    return start


@pytest.mark.parametrize("processes", ["", "<processes><process_info><pid>123</pid><used_memory>1000 MiB</used_memory></process_info></processes>"])
def test_gpu_check_maps_index_to_device_minor_and_allows_existing_work(tmp_path, monkeypatch, processes):
    _launcher(tmp_path)
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout=(f"<nvidia_smi_log><gpu><minor_number>7</minor_number>{processes}</gpu></nvidia_smi_log>"
                                                     if args[0] == "nvidia-smi" else ""), stderr="")
    monkeypatch.setattr(subprocess, "run", run)
    assert check_gpu_placement(tmp_path, 2) == "7"
    assert calls[0][0][1:3] == ["--id", "2"]
    assert calls[1][0][-1] == "--pbench-check-gpu"
    assert calls[1][1]["env"]["PBENCH_GPU"] == "7"


def test_gpu_check_rejects_old_launcher_before_running_it(tmp_path, monkeypatch):
    _launcher(tmp_path).write_text("#!/bin/sh\nexit 0\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("old launcher must not be executed as a probe"))
    with pytest.raises(ValueError, match="update"):
        check_gpu_placement(tmp_path, 0)


def test_gpu_check_rejects_failed_namespace_probe(tmp_path, monkeypatch):
    _launcher(tmp_path)
    def run(args, **kwargs):
        return (SimpleNamespace(returncode=0, stdout="<nvidia_smi_log><gpu><minor_number>0</minor_number></gpu></nvidia_smi_log>", stderr="") if args[0] == "nvidia-smi" else
                SimpleNamespace(returncode=78, stdout="", stderr="namespaces disabled"))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="namespaces disabled"):
        check_gpu_placement(tmp_path, 0)


def test_preflight_stop_is_available_before_attempt_creation(tmp_path, monkeypatch):
    from pbench.cli.run_suite import parse_args
    from tests.support.batch import make_batch
    directory, meta = make_batch(tmp_path, 1)
    monkeypatch.setattr(batch, "verify_resume", lambda *a, **k: (meta["config"], [tmp_path / "map_0.yaml"]))
    def preflight(*args, runtime_control, **kwargs):
        owner = load_json(data_dir_for(directory) / "active.json")
        assert owner["invocation_id"]
        runtime_control.refresh()
        from pbench.experiments.runtime_control import request_control
        request_control(directory, stop=True)
        raise KeyboardInterrupt
    monkeypatch.setattr(scheduler, "preflight", preflight)
    monkeypatch.setattr(scheduler, "run_dynamic_suite", lambda *a, **k: pytest.fail("stopped preflight dispatched maps"))
    args = parse_args(["demo", "--results-root", str(directory.parent)], resume=True)
    assert batch.run_batch(args, resume=True, supplied=["resume", "demo"]) == 130
    assert not list((data_dir_for(directory) / "maps").glob("*/attempt-*"))
    assert not (data_dir_for(directory) / "active.json").exists()
    assert not list((directory / "invocations").glob("*.json"))
    assert batch.scan_batch(directory)["lifecycle"] == "stopped"


def test_preflight_keeps_model_settings_and_uses_outer_cancellation(tmp_path, monkeypatch):
    _launcher(tmp_path)
    config = tmp_path / "runtime.yaml"
    config.write_text(yaml.safe_dump({"runtime": {"game_folder": str(tmp_path)}}))
    monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/tools/{tool}")
    model = {"name": "model", "total_timeout_seconds": 1800, "retry_attempts": 7}
    monkeypatch.setattr(scheduler, "_ping_model_settings", lambda *a, **k: model)
    control = SimpleNamespace(stop_requested=lambda: False)
    captured = {}
    def run(worker, jobs, **kwargs):
        captured.update(kwargs, model=jobs[0])
    monkeypatch.setattr("pbench.env.processes.run_spawn_jobs", run)
    assert scheduler.preflight("{}", config, None, runtime_control=control) == []
    assert captured["timeout_s"] == 60
    assert captured["stop_requested"]() is False
    control.stop_requested = lambda: True
    assert captured["stop_requested"]() is True
    assert captured["model"]["total_timeout_s"] == 1800
    assert captured["model"]["max_retries"] == 7


def test_recycle_signals_only_the_owned_process_group(tmp_path, monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if args[0] == "pgrep" else 0, stdout="")
    monkeypatch.setattr(subprocess, "run", run)
    assert scheduler.recycle_slot(None, 100, netconport=12000, process_group=12345, x_lock_root=tmp_path)
    signals = [args for args in calls if args[0] == "pkill"]
    assert len(signals) == 2
    assert all(args[args.index("-g") + 1] == "12345" for args in signals)


def test_failed_xvfb_start_does_not_attach_to_an_existing_display():
    from pbench.env.platform.x11 import XvfbDisplaySession
    session = XvfbDisplaySession(100, width=1280, height=720,
                                popen_factory=lambda *a, **k: SimpleNamespace(poll=lambda: 1),
                                sleep=lambda seconds: None)
    with pytest.raises(RuntimeError, match="refusing to use an existing display"):
        session.start()


def _error_worker(_):
    raise ValueError("worker failure")


def test_worker_exception_cancels_other_active_jobs(tmp_path):
    from pbench.env.processes import run_spawn_jobs
    before = {p.pid for p in mp.active_children()}
    with pytest.raises(ValueError, match="worker failure"):
        run_spawn_jobs(_error_worker, [1, 2], max_workers=2)
    assert {p.pid for p in mp.active_children()} == before


class KeywordOnlyError(RuntimeError):
    def __init__(self, message, *, status):
        super().__init__(message)
        self.status = status


def _keyword_error_worker(_):
    raise KeywordOnlyError("provider unavailable", status=503)


def _unpicklable_result_worker(_):
    return lambda: None


def _crashing_worker(_):
    os._exit(7)


@pytest.mark.parametrize("worker,message", [
    (_keyword_error_worker, "KeywordOnlyError: provider unavailable"),
    (_unpicklable_result_worker, "worker result serialization failed"),
    (_crashing_worker, "died without returning a result"),
])
def test_spawn_transport_failures_keep_diagnostics_and_release_workers(worker, message):
    from pbench.env.processes import run_spawn_jobs
    before = {p.pid for p in mp.active_children()}
    with pytest.raises(RuntimeError, match=message):
        run_spawn_jobs(worker, [None], max_workers=1)
    assert {p.pid for p in mp.active_children()} == before


def _cancellable_worker(args):
    started, marker = args
    started.set()
    time.sleep(30)
    Path(marker).write_text("should not finish")


def test_stop_callback_terminates_a_running_spawn_job(tmp_path):
    from pbench.env.processes import run_spawn_jobs
    started = mp.get_context("spawn").Event()
    marker = tmp_path / "finished"
    before = {p.pid for p in mp.active_children()}
    with pytest.raises(KeyboardInterrupt, match="user requested stop"):
        run_spawn_jobs(_cancellable_worker, [(started, str(marker))], max_workers=1,
                       timeout_s=10, stop_requested=started.is_set)
    assert started.is_set() and not marker.exists()
    assert {p.pid for p in mp.active_children()} == before


@pytest.mark.parametrize("vnc_port", [None, 12000])
def test_dynamic_runtime_keeps_lease_until_close(tmp_path, monkeypatch, vnc_port):
    from contextlib import contextmanager
    from pbench.experiments.runtime_factory import create_runtime
    from pbench.env.runtime import PortalRuntime
    held = []
    @contextmanager
    def reserve(*args, **kwargs):
        held.append(True)
        try:
            yield (parallel.ParallelPortalSlot(0, 100, 12000, 13000),)
        finally:
            held.clear()
    class Runtime:
        def __init__(self, cfg):
            self.cfg = cfg
            self.game_proc = None
            self.dbg = False
    config = tmp_path / "runtime.yaml"
    config.write_text(yaml.safe_dump({"runtime": {
        "enable_vnc_server": True, "vnc_server_port": vnc_port}}))
    monkeypatch.setattr(parallel, "reserve_parallel_slots", reserve)
    monkeypatch.setattr("pbench.env.runtime.PortalRuntime", Runtime)
    runtime = create_runtime(SimpleNamespace(runtime_config=config), dynamic_resources=True)
    assert held == [True]
    assert runtime.cfg.enable_vnc_server is True
    assert runtime.cfg.vnc_server_port == 13000
    assert runtime.cfg.portal_netconport == 12000
    PortalRuntime.close(runtime)
    assert held == []


def test_dynamic_runtime_failed_constructor_releases_lease(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from pbench.experiments.runtime_factory import create_runtime
    held = []
    @contextmanager
    def reserve(*args, **kwargs):
        held.append(True)
        try:
            yield (parallel.ParallelPortalSlot(0, 100, 12000, 13000),)
        finally:
            held.clear()
    def fail(cfg):
        raise RuntimeError("constructor failed")
    config = tmp_path / "runtime.yaml"
    config.write_text("runtime: {}")
    monkeypatch.setattr(parallel, "reserve_parallel_slots", reserve)
    monkeypatch.setattr("pbench.env.runtime.PortalRuntime", fail)
    with pytest.raises(RuntimeError, match="constructor failed"):
        create_runtime(SimpleNamespace(runtime_config=config), dynamic_resources=True)
    assert held == []


@pytest.mark.parametrize("gpu", [None, "invalid-device"])
def test_generated_launcher_preserves_plain_start_and_rejects_bad_gpu(tmp_path, gpu):
    import shutil
    bash = ("C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash"))
    if not bash or not Path(bash).is_file():
        pytest.skip("bash is unavailable")
    root = Path(__file__).resolve().parents[2]
    start = tmp_path / "game root" / "start"
    start.parent.mkdir()
    shutil.copyfile(root / "scripts/portal_start.sh", start)
    start.chmod(0o755)
    runner = start.parent / "portal2.sh"
    runner.parent.mkdir(parents=True, exist_ok=True)
    runner.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$PBENCH_TEST_MARKER"\n')
    runner.chmod(0o755)
    marker = tmp_path / "launched"
    env = {key: value for key, value in os.environ.items() if key != "PBENCH_GPU"}
    env["PBENCH_TEST_MARKER"] = marker.as_posix()
    if gpu is not None:
        env["PBENCH_GPU"] = gpu
    result = subprocess.run([bash, str(start), "12000"], env=env, capture_output=True, text=True, timeout=10)
    if gpu is None:
        assert result.returncode == 0, result.stderr
        assert "-netconport\n12000" in marker.read_text()
    else:
        assert result.returncode == 78
        assert not marker.exists()


def test_preflight_does_not_ping_a_broken_environment(tmp_path, monkeypatch):
    config = tmp_path / "runtime.yaml"
    config.write_text(yaml.safe_dump({"runtime": {"game_folder": str(tmp_path)}}))
    monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/tools/{tool}")
    monkeypatch.setattr(scheduler, "_ping_model_settings", lambda *a, **k: {"name": "model"})
    monkeypatch.setattr("pbench.env.processes.run_spawn_jobs", lambda *a, **k: pytest.fail("unexpected paid ping"))
    problems = scheduler.preflight("{}", config, None)
    assert any("launcher" in problem for problem in problems)


@pytest.mark.parametrize("stage", ["before_preflight", "between_gpus", "during_ping"])
def test_preflight_drain_cancels_checks_and_model_ping(tmp_path, monkeypatch, stage):
    config = tmp_path / "runtime.yaml"
    config.write_text(yaml.safe_dump({"runtime": {"game_folder": str(tmp_path)}}))
    draining = threading.Event()
    control = SimpleNamespace(stop_requested=lambda: False, drain_requested=draining.is_set)
    gpu_checks = []
    ping_calls = []
    monkeypatch.setattr(parallel, "assert_spawnable_interpreter", lambda: None)
    monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/tools/{tool}")
    monkeypatch.setattr(scheduler, "_check_gpus_available", lambda ids: None)
    monkeypatch.setattr("pbench.env.launch_checks.validate_launcher", lambda folder: None)
    monkeypatch.setattr(scheduler, "_ping_model_settings", lambda *a, **k: {"name": "model"})

    def check_gpu(folder, gpu):
        gpu_checks.append(gpu)
        if stage == "between_gpus":
            draining.set()

    def run_ping(worker, jobs, *, stop_requested, **kwargs):
        ping_calls.append(True)
        assert not stop_requested()
        draining.set()
        if stop_requested():
            raise KeyboardInterrupt("user requested stop")
        pytest.fail("drain did not cancel the model ping")

    monkeypatch.setattr("pbench.env.launch_checks.check_gpu_placement", check_gpu)
    monkeypatch.setattr("pbench.env.processes.run_spawn_jobs", run_ping)
    if stage == "before_preflight":
        draining.set()
    with pytest.raises(KeyboardInterrupt, match="user requested stop"):
        scheduler.preflight("{}", config, None, gpu_ids=[0, 1], runtime_control=control)
    assert gpu_checks == ([] if stage == "before_preflight" else
                          [0] if stage == "between_gpus" else [0, 1])
    assert len(ping_calls) == (1 if stage == "during_ping" else 0)
