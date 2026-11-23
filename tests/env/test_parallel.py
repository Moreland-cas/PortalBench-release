from __future__ import annotations

import pickle
from types import SimpleNamespace

import pytest

from pbench.env import parallel


class FakePortalRuntime:
    instances = []

    def __init__(self, cfg):
        self.cfg = cfg
        self.instances.append(self)


def test_allocate_parallel_slots_assigns_distinct_resources(monkeypatch):
    monkeypatch.setattr(
        parallel,
        "find_free_xvfb_displays",
        lambda *, start_display, n: list(range(start_display, start_display + n)),
    )
    monkeypatch.setattr(
        parallel,
        "find_free_ports",
        lambda *, start_port, n: list(range(start_port, start_port + n)),
    )

    slots = parallel.allocate_parallel_slots(
        2,
        start_display=200,
        start_console_port=22000,
        vnc_server_port_base=23000,
        enable_vnc_server=True,
        seed=10,
    )

    assert [slot.rank for slot in slots] == [0, 1]
    assert [slot.xvfb_display_id for slot in slots] == [200, 201]
    assert [slot.portal_netconport for slot in slots] == [22000, 22001]
    assert [slot.vnc_server_port for slot in slots] == [23000, 23001]
    assert [slot.seed for slot in slots] == [10, 11]
    assert all(slot.enable_vnc_server for slot in slots)


def test_make_runtime_uses_isolated_copy_and_single_portal_runtime():
    FakePortalRuntime.instances.clear()
    base_cfg = SimpleNamespace(use_speedhack=False, launch_game=False)
    slot = parallel.ParallelPortalSlot(
        rank=0,
        xvfb_display_id=200,
        portal_netconport=22000,
        vnc_server_port=23000,
        enable_vnc_server=False,
        seed=7,
    )

    factory = parallel.make_runtime(
        base_cfg,
        slot,
        runtime_factory=FakePortalRuntime,
    )
    factory = pickle.loads(pickle.dumps(factory))
    env = factory()

    assert env is FakePortalRuntime.instances[0]
    assert env.cfg is not base_cfg
    assert env.cfg.launch_game is True
    assert env.cfg.display_backend == "xvfb"
    assert env.cfg.xvfb_display_id == 200
    assert env.cfg.portal_netconport == 22000
    assert env.cfg.vnc_server_port == 23000
    assert env.cfg.use_speedhack is False
    assert base_cfg.launch_game is False
    assert not hasattr(base_cfg, "display_backend")


def test_allocate_parallel_slots_rejects_negative_count():
    with pytest.raises(ValueError, match="count must be non-negative"):
        parallel.allocate_parallel_slots(-1)


def test_two_tasks_can_reserve_ten_lanes_each_on_same_gpu(tmp_path, monkeypatch):
    # Use real leases and TCP probes; only X11 discovery needs replacement
    # on hosts without a running X server. GPU placement is not a busy lock.
    monkeypatch.setattr(parallel, "_resource_lock_path",
                        lambda kind, number: tmp_path / f"{kind}-{number}.lock")

    def display(start):
        while not parallel._resource_available("display", start):
            start += 1
        return start

    monkeypatch.setattr(parallel, "_find_free_xvfb_display", display)
    kwargs = dict(gpu_ids=[0], start_display=300, start_console_port=34000, vnc_server_port_base=35000)
    with parallel.reserve_parallel_slots(10, **kwargs) as task_a:
        with parallel.reserve_parallel_slots(10, **kwargs) as task_b:
            assert len(task_a) == len(task_b) == 10
            assert all(s.gpu == 0 for s in (*task_a, *task_b))
            assert len({s.xvfb_display_id for s in (*task_a, *task_b)}) == 20
            assert len({p for s in (*task_a, *task_b) for p in (s.portal_netconport, s.vnc_server_port)}) == 40
            # B releasing its leases does not release A's still-owned lanes.
        assert all(not parallel._resource_available("display", s.xvfb_display_id) for s in task_a)


def test_assert_spawnable_interpreter_rejects_missing_executable():
    with pytest.raises(RuntimeError, match="LD_LIBRARY_PATH"):
        parallel.assert_spawnable_interpreter(
            executable="/nonexistent/AppImage/python"
        )


def test_assert_spawnable_interpreter_accepts_current_interpreter():
    parallel.assert_spawnable_interpreter()


def _double_worker(job):
    return job * 2


def _slow_worker(job):
    import os
    import time
    from pathlib import Path
    marker, started = job
    started.set()
    time.sleep(30)
    Path(marker).write_text(str(os.getpid()))


def test_run_parallel_jobs_returns_worker_results():
    assert parallel.run_parallel_jobs(_double_worker, [1, 2, 3], max_workers=2) == [2, 4, 6]


def test_run_parallel_jobs_times_out_and_cancels(tmp_path):
    import multiprocessing as mp
    started = mp.get_context("spawn").Event()
    marker = tmp_path / "finished.txt"
    before = {p.pid for p in mp.active_children()}
    with pytest.raises(TimeoutError, match="unfinished"):
        parallel.run_parallel_jobs(
            _slow_worker, [(str(marker), started)], max_workers=1, timeout_s=4
        )
    assert started.is_set()  # This was running, not merely a cancelled queue item.
    assert not marker.exists()
    assert {p.pid for p in mp.active_children()} == before


def test_allocate_parallel_slots_round_robins_gpus(monkeypatch):
    monkeypatch.setattr(
        parallel,
        "find_free_xvfb_displays",
        lambda *, start_display, n: list(range(start_display, start_display + n)),
    )
    monkeypatch.setattr(
        parallel,
        "find_free_ports",
        lambda *, start_port, n: list(range(start_port, start_port + n)),
    )

    slots = parallel.allocate_parallel_slots(5, gpu_ids=[4, 5, 6])

    assert [slot.gpu for slot in slots] == [4, 5, 6, 4, 5]


def test_allocate_parallel_slots_without_gpus_leaves_placement_unset(monkeypatch):
    monkeypatch.setattr(
        parallel,
        "find_free_xvfb_displays",
        lambda *, start_display, n: list(range(start_display, start_display + n)),
    )
    monkeypatch.setattr(
        parallel,
        "find_free_ports",
        lambda *, start_port, n: list(range(start_port, start_port + n)),
    )

    slots = parallel.allocate_parallel_slots(2)

    assert all(slot.gpu is None for slot in slots)


def test_make_runtime_injects_slot_gpu_into_config():
    FakePortalRuntime.instances.clear()
    base_cfg = SimpleNamespace(use_speedhack=False, launch_game=False)
    slot = parallel.ParallelPortalSlot(
        rank=0,
        xvfb_display_id=200,
        portal_netconport=22000,
        vnc_server_port=23000,
        gpu=4,
    )

    parallel.make_runtime(base_cfg, slot, runtime_factory=FakePortalRuntime)()

    assert FakePortalRuntime.instances[-1].cfg.gpu == 4
    # The caller's namespace is not mutated (deep-copied per lane).
    assert not hasattr(base_cfg, "gpu")
