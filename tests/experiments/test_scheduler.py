"""Shared batch scheduler, worker isolation, preflight and snapshot tests."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from pbench.io import atomic_write_json

import pytest
import yaml

from pbench.experiments import scheduler, results
from pbench.experiments import batch_config as suite_config
from pbench.experiments.scheduler import (
    SuiteJob, TimingLog, _entry_from_summary, _run_job,
    preflight, read_game_folder,
)
from pbench.experiments.results import read_last_run_end
from pbench.experiments.batch_config import dump_config, load_batch_snapshot, render_batch_config
from pbench.experiments.supervision import RunIntegrityError

def _template_text(track):
    from pbench.experiments.composition import compose
    return dump_config(compose(track, "pbench_baseline_harness", "openai_6_1_sol_xhigh")[0])



SUITE_NAMES = (
    "main",
    "layout",
    "solution",
    "solution_ego",
)



class TestSuiteTemplates:
    def _render(self, tmp_path, name="main"):
        template = load_batch_snapshot(_template_text(name))
        return render_batch_config(
            template,
            runtime_config=Path("/rt.yaml"),
            map_yaml=Path("/maps/m.yaml"),
            time_limit=300,
            max_model_calls=300,
            output_dir=tmp_path,
        )

    @pytest.mark.parametrize("name", SUITE_NAMES)
    def test_shipped_templates_are_valid_yaml_without_driver_keys(self, name):
        text = _template_text(name)
        template = load_batch_snapshot(text)
        assert isinstance(template, dict)
        assert "sk-" not in text  # no committed secrets

    def test_render_injects_driver_owned_keys(self, tmp_path):
        config = self._render(tmp_path)
        assert config["runtime_config"] == str(Path("/rt.yaml"))
        assert config["environment"]["map_yaml"] == str(Path("/maps/m.yaml"))
        assert config["run"]["time_limit_seconds"] == 300
        assert config["run"]["max_model_calls"] == 300
        assert config["run"]["output_dir"] == str(tmp_path)
        assert config["agent_model"]["api_key"] is None
        # Template stays track-only content: no budgets leaked from render.
        assert "time_limit_seconds" not in load_batch_snapshot(
            _template_text("main")
        )["run"]

    def test_render_does_not_mutate_the_template(self, tmp_path):
        template = load_batch_snapshot(_template_text("main"))
        before = yaml.safe_dump(template, sort_keys=True)
        render_batch_config(
            template,
            runtime_config=Path("/rt.yaml"),
            map_yaml=Path("/maps/m.yaml"),
            time_limit=1,
            max_model_calls=1,
            output_dir=tmp_path,
        )
        assert yaml.safe_dump(template, sort_keys=True) == before

    def test_rendered_config_round_trips_through_the_strict_loader(self, tmp_path):
        (tmp_path / "runtime.yaml").write_text("runtime: {}\n", encoding="utf-8")
        (tmp_path / "map.yaml").write_text("map_id: test/map\n", encoding="utf-8")
        template = load_batch_snapshot(_template_text("main"))
        config = render_batch_config(
            template,
            runtime_config=tmp_path / "runtime.yaml",
            map_yaml=tmp_path / "map.yaml",
            time_limit=300,
            max_model_calls=300,
            output_dir=tmp_path,
        )
        path = tmp_path / "rendered.yaml"
        path.write_text(dump_config(config), encoding="utf-8")

        from pbench.experiments.run_config import load_experiment_config

        loaded = load_experiment_config(path)
        assert loaded.run.time_limit_seconds == 300.0
        assert loaded.agent.settings["model"]["api_key"] is None

    def test_template_setting_a_driver_owned_key_is_rejected(self):
        for text in (
            "runtime_config: /rt.yaml\n",
            "environment:\n  map_yaml: /m.yaml\n",
            "run:\n  time_limit_seconds: 300\n",
            "agent_model:\n  api_key: null\n",
        ):
            with pytest.raises(ValueError, match="driver-owned"):
                load_batch_snapshot(text)

    def test_non_mapping_and_invalid_yaml_templates_are_rejected(self):
        with pytest.raises(ValueError, match="mapping"):
            load_batch_snapshot("- a\n- b\n")
        with pytest.raises(ValueError, match="not valid YAML"):
            load_batch_snapshot("a: [unclosed\n")



class TestRunJsonlScan:
    def _write_log(self, run_dir: Path, records: list[dict]) -> Path:
        run_dir.mkdir(parents=True)
        (run_dir / "decisions.jsonl").write_text(
            "\n".join(json.dumps(record) for record in records) + "\ntorn line\n",
            encoding="utf-8",
        )
        return run_dir

    def test_skips_unparseable_lines_and_filters_type(self, tmp_path):
        run_dir = self._write_log(
            tmp_path / "run1",
            [
                {"type": "model_response", "api_seconds": 1.0, "usage": {}},
                {"type": "run_end", "stop_reason": "time_limit"},
                "not-a-dict",
            ],
        )
        types = [record["type"] for record in results.iter_run_records(run_dir)]
        assert types == ["model_response", "run_end"]

    def test_read_last_run_end_prefers_last(self, tmp_path):
        run_dir = self._write_log(
            tmp_path / "run1",
            [
                {"type": "run_end", "stop_reason": "interrupted"},
                {"type": "run_end", "stop_reason": "completed", "completed": True},
            ],
        )
        end = read_last_run_end(run_dir)
        assert end["stop_reason"] == "completed"

    def test_read_last_run_end_missing_dir(self, tmp_path):
        assert read_last_run_end(tmp_path / "missing") == {}



class TestTimingLog:
    def test_incremental_atomic_write(self, tmp_path):
        path = tmp_path / "timing_suite.json"
        log = TimingLog.create(path, suite="s", arm="serial", workers=1)
        assert json.loads(path.read_text(encoding="utf-8"))["arm"] == "serial"
        log.add({"map": "a.yaml", "status": "completed"}, total_wall_seconds=5.0)
        log.add({"map": "b.yaml", "status": "time_limit"}, total_wall_seconds=9.5)
        log.finish(9.5, complete=True)
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["complete"] is True
        assert [run["map"] for run in payload["runs"]] == ["a.yaml", "b.yaml"]
        assert payload["total_wall_seconds"] == 9.5
        assert not list(tmp_path.glob("*.tmp"))

    def testatomic_write_json_creates_parents(self, tmp_path):
        target = tmp_path / "nested" / "out.json"
        atomic_write_json(target, {"ok": True})
        assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}



def test_read_game_folder(tmp_path):
    config = tmp_path / "runtime.yaml"
    config.write_text(
        "runtime:\n  game_folder: /opt/portal2\n  display_backend: xvfb\n",
        encoding="utf-8",
    )
    assert read_game_folder(config) == "/opt/portal2"
    flat = tmp_path / "flat.yaml"
    flat.write_text("game_folder: /flat\n", encoding="utf-8")
    assert read_game_folder(flat) == "/flat"



def _job() -> SuiteJob:
    return SuiteJob(
        config_path="/configs/map_00.yaml",
        map_name="map_a.yaml",
        rank=3,
        xvfb_display_id=207,
        portal_netconport=22007,
        vnc_server_port=23007,
    )



def _patch_worker_stack(monkeypatch, *, runtime, experiment):
    """Patch the modules _run_job imports lazily at call time."""
    import pbench.env.parallel as parallel

    monkeypatch.setattr(parallel, "ParallelPortalSlot", lambda **kwargs: SimpleNamespace(**kwargs))
    monkeypatch.setattr(parallel, "make_runtime", lambda cfg, slot: (lambda: runtime))
    monkeypatch.setattr(
        "pbench.experiments.run_config.load_experiment_config",
        lambda path: SimpleNamespace(runtime_config="/rt.yaml"),
    )
    monkeypatch.setattr(
        "pbench.experiments.runtime_factory.load_yaml_mapping",
        lambda path: {"runtime": {}},
    )
    monkeypatch.setattr("pbench.experiments.runner.run_experiment", experiment)



class TestWorker:
    @pytest.mark.parametrize("nested", [True, False])
    def test_run_job_resolves_game_folder_relative_to_runtime_yaml(
        self, monkeypatch, tmp_path, nested
    ):
        import pbench.env.parallel as parallel

        runtime = SimpleNamespace(close=lambda: None)
        _patch_worker_stack(
            monkeypatch, runtime=runtime,
            experiment=lambda rt, cfg: {"stop_reason": "completed", "completed": True},
        )
        runtime_config = tmp_path / "checkout" / "configs" / "runtime.yaml"
        game_folder = runtime_config.parent.parent / "Portal 2"
        mapping = {"game_folder": "../Portal 2"}
        loaded = {"runtime": mapping} if nested else mapping
        monkeypatch.setattr(
            "pbench.experiments.run_config.load_experiment_config",
            lambda path: SimpleNamespace(runtime_config=runtime_config),
        )
        monkeypatch.setattr(
            "pbench.experiments.runtime_factory.load_yaml_mapping", lambda path: loaded,
        )
        captured = {}

        def make_runtime(cfg, slot):
            captured["game_folder"] = cfg.game_folder
            return lambda: runtime

        monkeypatch.setattr(parallel, "make_runtime", make_runtime)
        unrelated = tmp_path / "unrelated"
        unrelated.mkdir()
        monkeypatch.chdir(unrelated)

        entry = _run_job(_job())

        assert entry["error"] is None
        assert captured["game_folder"] == str(game_folder.resolve())
        assert mapping["game_folder"] == "../Portal 2"

    def test_run_job_reports_summary_and_closes_runtime(self, monkeypatch):
        runtime = SimpleNamespace(closed=False)

        def close():
            runtime.closed = True

        runtime.close = close
        summary = {
            "stop_reason": "time_limit",
            "completed": False,
            "log_path": "/results/native-x/decisions.jsonl",
            "wall_elapsed_seconds": 1800.0,
            "model_api_seconds": 1400.0,
            "model_call_count": 119,
        }
        _patch_worker_stack(
            monkeypatch,
            runtime=runtime,
            experiment=lambda rt, cfg: summary,
        )

        entry = _run_job(_job())

        assert entry["status"] == "time_limit"
        assert Path(entry["run_dir"]) == Path("/results/native-x")
        assert entry["run_end_present"] is True
        assert entry["model_call_count"] == 119
        assert entry["display"] == 207
        assert entry["error"] is None
        assert runtime.closed is True

    def test_run_job_uses_attached_summary_on_exception(self, monkeypatch):
        runtime = SimpleNamespace(close=lambda: None)

        def boom(rt, cfg):
            exc = RuntimeError("api dead")
            exc.pbench_run_summary = {
                "stop_reason": "agent_error",
                "completed": False,
                "log_path": "/results/native-y/decisions.jsonl",
            }
            raise exc

        _patch_worker_stack(monkeypatch, runtime=runtime, experiment=boom)

        entry = _run_job(_job())

        assert entry["status"] == "agent_error"
        assert entry["run_end_present"] is True
        assert "api dead" in entry["error"]

    @pytest.mark.parametrize("error_type,scope", [(ValueError, "map"), (RunIntegrityError, "batch")])
    def test_bad_config_reports_correct_scope_without_a_run_summary(self, monkeypatch, error_type, scope):
        import pbench.env.parallel as parallel

        runtime = SimpleNamespace(close=lambda: None)

        def broken_load(path):
            raise error_type("bad template")

        monkeypatch.setattr(parallel, "ParallelPortalSlot", lambda **kwargs: SimpleNamespace(**kwargs))
        monkeypatch.setattr(parallel, "make_runtime", lambda cfg, slot: (lambda: runtime))
        monkeypatch.setattr("pbench.experiments.run_config.load_experiment_config", broken_load)

        entry = _run_job(_job())

        assert entry["status"] == "config_error"
        assert entry["failure_phase"] == "config"
        assert entry["failure_scope"] == scope
        assert entry["run_end_present"] is False
        assert "bad template" in entry["error"]



def test_entry_from_summary_defaults():
    entry = _entry_from_summary(_job(), {}, error=None)
    assert entry["status"] == "worker_error"
    assert entry["run_end_present"] is False
    assert entry["run_dir"] is None


def test_entry_transports_service_category_and_persistence_failure():
    entry = _entry_from_summary(_job(), {"stop_reason": "model_service_error",
        "error": {"category": "billing"}, "persistence_error": "events write failed"}, error="API failure")
    assert entry["error_category"] == "billing"
    assert entry["persistence_error"] == "events write failed"


@pytest.mark.parametrize("with_summary", [True, False])
def test_worker_transports_failed_log_persistence(monkeypatch, with_summary):
    def fail(rt, cfg):
        exc = OSError("original error")
        exc.pbench_persistence_error = "log disk full"
        if with_summary:
            exc.pbench_run_summary = {"stop_reason": "environment_error"}
        raise exc

    _patch_worker_stack(monkeypatch, runtime=SimpleNamespace(close=lambda: None), experiment=fail)
    entry = _run_job(_job())
    assert entry["persistence_error"] == "log disk full"
    assert entry["run_end_present"] == with_summary



class TestDispatchPolicy:
    @pytest.mark.parametrize("category", ["authentication_or_permission", "billing", "request_configuration"])
    def test_explicit_shared_service_error_closes_dispatch(self, category):
        from pbench.experiments.supervision import dispatch_stop_reason
        assert category in dispatch_stop_reason({"status": "model_service_error", "error_category": category})

    @pytest.mark.parametrize("category", ["rate_limit", "provider_unavailable", "transport_timeout",
        "transport_connection", "incomplete_stream", "provider_protocol", "provider_refusal", None])
    def test_exhausted_transient_or_refusal_recovery_is_map_local(self, category):
        from pbench.experiments.supervision import dispatch_stop_reason
        assert dispatch_stop_reason({"status": "model_service_error", "error_category": category}) is None

    @pytest.mark.parametrize("entry", [
        {"status": "config_error"}, {"status": "setup_error"}, {"status": "agent_error"},
        {"status": "time_limit", "model_error_categories": {"model_output_truncated": 300}},
    ])
    def test_local_errors_and_truncation_do_not_close_dispatch(self, entry):
        from pbench.experiments.supervision import dispatch_stop_reason
        assert dispatch_stop_reason(entry) is None

    @pytest.mark.parametrize("entry", [
        {"failure_scope": "batch", "error": "frozen conditions changed"},
        {"status": "internal_error", "error": "bookkeeping failed"},
        {"persistence_error": "disk full"},
    ])
    def test_integrity_or_bookkeeping_failure_closes_dispatch(self, entry):
        from pbench.experiments.supervision import dispatch_stop_reason
        assert dispatch_stop_reason(entry)


class TestPreflight:
    @pytest.fixture(autouse=True)
    def in_process_ping(self, monkeypatch):
        monkeypatch.setattr("pbench.env.processes.run_spawn_jobs",
                            lambda worker, jobs, **kwargs: [worker(job) for job in jobs])

    def _template(self):
        return _template_text("main")

    def test_reports_missing_tools_and_game_folder(self, tmp_path, monkeypatch):
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: None)
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text("runtime:\n  game_folder: /no/such/game\n", encoding="utf-8")
        monkeypatch.setattr(
            scheduler, "_ping_model_settings", lambda template, **kwargs: {"name": None}
        )
        problems = preflight(self._template(), runtime_config, None)
        assert any("PATH" in problem for problem in problems)
        assert any("game_folder" in problem for problem in problems)

    def test_api_ping_failure_lists_problem(self, tmp_path, monkeypatch):
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text(yaml.safe_dump({"runtime": {"game_folder": str(tmp_path)}}), encoding="utf-8")
        start = tmp_path / "start"
        start.write_text("#!/bin/sh\nexit 0\n")
        start.chmod(0o755)
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/usr/bin/{tool}")
        monkeypatch.setattr(
            scheduler,
            "_ping_model_settings",
            lambda template, **kwargs: {"name": "test-model", "base_url": None, "proxy_url": None},
        )

        def dead_call(*args, **kwargs):
            raise TimeoutError("no route to gateway")

        import pbench.harnesses.common.model_client as utils

        monkeypatch.setattr(utils, "call_llm", dead_call)
        problems = preflight(self._template(), runtime_config, None)
        assert any("API ping failed" in problem and "OPENAI_API_KEY" in problem for problem in problems)

    def test_spawnable_interpreter_problem_forwarded(self, tmp_path, monkeypatch):
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text("runtime:\n  game_folder: /tmp\n", encoding="utf-8")
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/usr/bin/{tool}")
        monkeypatch.setattr(
            scheduler, "_ping_model_settings", lambda template, **kwargs: {"name": None}
        )

        def fake_assert(executable=None):
            raise RuntimeError("sys.executable does not exist ... env -u LD_LIBRARY_PATH")

        import pbench.env.parallel as parallel

        monkeypatch.setattr(parallel, "assert_spawnable_interpreter", fake_assert)
        problems = preflight(self._template(), runtime_config, None)
        assert any("LD_LIBRARY_PATH" in problem for problem in problems)


    @pytest.mark.parametrize(
        "template_model",
        [
            {"name": "random", "random": True},
            {"name": "random-seeded"},
        ],
    )
    def test_template_random_models_skip_the_api_ping(
        self, tmp_path, monkeypatch, template_model
    ):
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text("runtime:\n  game_folder: /tmp\n", encoding="utf-8")
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/usr/bin/{tool}")
        monkeypatch.setattr(
            scheduler, "_ping_model_settings", lambda template, **kwargs: template_model
        )

        def dead_call(*args, **kwargs):
            raise TimeoutError("no route to gateway")

        import pbench.harnesses.common.model_client as utils

        monkeypatch.setattr(utils, "call_llm", dead_call)
        problems = preflight(self._template(), runtime_config, None)
        assert not any("API ping failed" in problem for problem in problems)



    def test_missing_model_name_reports_configuration_error(self, tmp_path, monkeypatch):
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text("runtime:\n  game_folder: /tmp\n", encoding="utf-8")
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/usr/bin/{tool}")
        monkeypatch.setattr(
            scheduler, "_ping_model_settings", lambda template, **kwargs: {"name": None}
        )
        problems = preflight(self._template(), runtime_config, None)
        assert any("agent_model.name" in problem for problem in problems)

    def test_driver_owned_key_in_template_is_a_preflight_problem(
        self, tmp_path, monkeypatch
    ):
        runtime_config = tmp_path / "runtime.yaml"
        runtime_config.write_text("runtime:\n  game_folder: /tmp\n", encoding="utf-8")
        monkeypatch.setattr(scheduler.shutil, "which", lambda tool: f"/usr/bin/{tool}")
        bad_template = "runtime_config: /rt.yaml\nagent:\n  method: pbench_baseline_harness\n"
        problems = preflight(bad_template, runtime_config, None)
        assert any("template rejected" in problem and "driver-owned" in problem for problem in problems)




def _fake_slot(rank=0, display=101, port=12001, vnc=13001, gpu=None):
    return SimpleNamespace(
        rank=rank,
        xvfb_display_id=display,
        portal_netconport=port,
        vnc_server_port=vnc,
        gpu=gpu,
    )



class TestRecycleSlot:
    @staticmethod
    def _fake_subprocess(monkeypatch, pgrep_stdout=""):
        """Fake pkill (recorded) + pgrep (reports pgrep_stdout) via one patch."""
        launched = []

        def fake_run(args, **kwargs):
            if args[0] == "pgrep":
                alive = bool(pgrep_stdout.strip())
                return SimpleNamespace(
                    returncode=0 if alive else 1, stdout=pgrep_stdout
                )
            launched.append(args)
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(scheduler.subprocess, "run", fake_run)
        return launched

    def test_kills_only_this_lanes_display_and_port(self, tmp_path, monkeypatch):
        launched = self._fake_subprocess(monkeypatch)
        own_lock = tmp_path / ".X101-lock"
        own_sock = tmp_path / ".X11-unix" / "X101"
        other_lock = tmp_path / ".X110-lock"
        for path in (own_lock, own_sock, other_lock):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

        assert (
            scheduler.recycle_slot(
                "/game", 101, netconport=12001, x_lock_root=tmp_path
            )
            is True
        )

        patterns = [args[-1] for args in launched]
        # Lane-scoped only: never the shared game-folder pattern, which under
        # a dynamic pool would kill every other lane's running game.
        assert patterns == [
            r"Xvfb :101([[:space:]]|$)",
            r"-netconport 12001([[:space:]]|$)",
        ]
        assert not own_lock.exists()
        assert not own_sock.exists()
        assert other_lock.exists()  # other lanes untouched

    def test_without_port_kills_only_the_display(self, tmp_path, monkeypatch):
        launched = self._fake_subprocess(monkeypatch)
        scheduler.recycle_slot("/game", 42, x_lock_root=tmp_path)
        assert [args[-1] for args in launched] == [r"Xvfb :42([[:space:]]|$)"]

    def test_missing_locks_are_fine(self, tmp_path, monkeypatch):
        self._fake_subprocess(monkeypatch)
        assert (
            scheduler.recycle_slot("/game", 42, netconport=5001, x_lock_root=tmp_path)
            is True
        )

    def test_locks_removed_only_after_confirmed_death(self, tmp_path, monkeypatch):
        """The unlink must wait for process death: removing the path while the
        dying Xvfb still holds the socket bind hands the next Xvfb an
        EADDRINUSE loss ("server already running")."""
        own_lock = tmp_path / ".X101-lock"
        own_sock = tmp_path / ".X11-unix" / "X101"
        for path in (own_lock, own_sock):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

        # pgrep reports the Xvfb alive for the first two polls, then dead. The
        # lock must still exist on the poll that first reports death.
        state = {"polls": 0}
        lock_seen_alive = []

        def fake_run(args, **kwargs):
            if args[0] == "pgrep":
                state["polls"] += 1
                alive = state["polls"] <= 2
                lock_seen_alive.append(own_lock.exists())
                return SimpleNamespace(
                    returncode=0 if alive else 1, stdout="4242\n" if alive else ""
                )
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(scheduler.subprocess, "run", fake_run)

        assert (
            scheduler.recycle_slot(
                "/game",
                101,
                netconport=12001,
                x_lock_root=tmp_path,
                death_poll_s=0.001,
            )
            is True
        )
        assert state["polls"] >= 3  # at least two alive polls per pattern + the dead confirmation
        # Every poll — including the ones that confirmed death — still saw the
        # lock: unlink happened strictly after the death confirmation.
        assert all(lock_seen_alive)
        assert not own_lock.exists()
        assert not own_sock.exists()

    def test_survivor_past_deadline_poisons_and_keeps_locks(self, tmp_path, monkeypatch):
        """A process that outlives SIGKILL (D-state) must fail the recycle:
        the lane is not reusable, and blindly unlinking its locks would just
        reproduce the bind race."""
        own_lock = tmp_path / ".X101-lock"
        own_sock = tmp_path / ".X11-unix" / "X101"
        for path in (own_lock, own_sock):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

        def fake_run(args, **kwargs):
            if args[0] == "pgrep":
                return SimpleNamespace(returncode=0, stdout="4242\n")
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(scheduler.subprocess, "run", fake_run)

        assert (
            scheduler.recycle_slot(
                "/game",
                101,
                netconport=12001,
                x_lock_root=tmp_path,
                death_timeout_s=0.05,
                death_poll_s=0.01,
            )
            is False
        )
        assert own_lock.exists()
        assert own_sock.exists()



class TestDrainResult:
    def _job(self):
        return SuiteJob(
            config_path="/c.yaml",
            map_name="m.yaml",
            rank=0,
            xvfb_display_id=1,
            portal_netconport=2,
            vnc_server_port=3,
        )

    def test_returns_put_entry_even_after_process_death(self):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")

        class DeadProc:
            pid = 999
            _alive = False

            def is_alive(self):
                return self._alive

        q = ctx.Queue()
        q.put({"status": "time_limit"})
        entry = scheduler._drain_result(DeadProc(), q, 5.0, self._job())
        assert entry["status"] == "time_limit"

    def test_dead_process_without_result_is_worker_error(self):
        import multiprocessing as mp

        ctx = mp.get_context()

        class DeadProc:
            pid = 999
            exitcode = -9

            def is_alive(self):
                return False

        entry = scheduler._drain_result(DeadProc(), ctx.Queue(), 1.0, self._job())
        assert "exitcode=-9" in entry["error"]
        assert entry["status"] == "worker_error"
        assert entry["run_end_present"] is False

    def test_deadline_expires_into_job_timeout(self):
        import multiprocessing as mp

        ctx = mp.get_context()

        class AliveProc:
            pid = 999

            def is_alive(self):
                return True

        entry = scheduler._drain_result(AliveProc(), ctx.Queue(), 0.2, self._job())
        assert entry["status"] == "job_timeout"

    @pytest.mark.parametrize("stop_poll", [1, 2])
    def test_stop_during_result_wait_is_interrupted(self, stop_poll):
        import queue
        import time

        state = {"stopping": False, "polls": 0}

        class ResultQueue:
            def get(self, **kwargs):
                state["polls"] += 1
                if state["polls"] == stop_poll:
                    state["stopping"] = True
                raise queue.Empty

        control = SimpleNamespace(stop_requested=lambda: state["stopping"], job_timeout=lambda: 30)
        proc = SimpleNamespace(is_alive=lambda: False, exitcode=-9)
        entry = scheduler._drain_result(proc, ResultQueue(), 30, self._job(),
                                        runtime_control=control, started_monotonic=time.monotonic())
        assert entry["status"] == "interrupted"
        assert entry["error"] == "user requested batch stop"



class TestDynamicSuite:
    """run_dynamic_suite with the process layer stubbed: queue semantics only."""

    def _install(self, monkeypatch, workers, statuses, recycle=True):
        slots = [
            _fake_slot(rank=i, display=200 + i, port=22000 + i, vnc=23000 + i)
            for i in range(workers)
        ]

        def fake_allocate(n, **kwargs):
            assert n == workers
            gpu_ids = kwargs.get("gpu_ids")
            for slot in slots:
                slot.gpu = gpu_ids[slot.rank % len(gpu_ids)] if gpu_ids else None
            return tuple(slots)

        import pbench.env.parallel as parallel

        monkeypatch.setattr(parallel, "allocate_parallel_slots", fake_allocate)
        monkeypatch.setattr(scheduler, "recycle_slot", lambda *a, **k: recycle)

        import multiprocessing as mp

        counter = {"pid": 3000}

        class FakeProc:
            def __init__(self, target=None, args=()):
                counter["pid"] += 1
                self.pid = counter["pid"]

            def start(self):
                pass

            def is_alive(self):
                return False

            def join(self, timeout=None):
                pass

        class FakeCtx:
            def Event(self):
                import threading
                event = threading.Event()
                event.set()
                return event

            def Queue(self):
                return mp.get_context().Queue()

            def Process(self, target=None, args=()):
                return FakeProc(target, args)

        monkeypatch.setattr(scheduler, "_spawn_context", FakeCtx)

        remaining = list(statuses)

        def fake_drain(proc, q, timeout_s, job):
            outcome = remaining.pop(0) if remaining else "time_limit"
            outcome = outcome if isinstance(outcome, dict) else {"status": outcome}
            return {
                "config": Path(job.config_path).name,
                "map": job.map_name,
                "status": outcome["status"],
                "run_end_present": True,
                "completed": outcome["status"] == "completed",
                "error": None,
                **outcome,
            }

        monkeypatch.setattr(scheduler, "_drain_result", fake_drain)

    def _run(self, monkeypatch, tmp_path, n_maps, statuses, *, workers=1, attempt_base=None, recycle=True):
        self._install(monkeypatch, workers, statuses, recycle=recycle)
        return self._execute(tmp_path, n_maps, workers=workers, attempt_base=attempt_base)

    def _execute(self, tmp_path, n_maps, *, workers=1, attempt_base=None, **kwargs):
        timing = TimingLog.create(
            tmp_path / "timing.json", suite="s", arm="parallel", workers=workers
        )
        config_paths = [tmp_path / f"map_{i:02d}.yaml" for i in range(n_maps)]
        map_names = [f"m{i}.yaml" for i in range(n_maps)]
        return scheduler.run_dynamic_suite(
            config_paths,
            map_names,
            workers=workers,
            job_timeout_s=60,
            game_folder="/game",
            output_dir=tmp_path,
            timing=timing,
            display_base=200,
            console_port_base=22000,
            vnc_port_base=23000,
            attempt_base=attempt_base,
            **kwargs,
        )

    def test_all_ok_across_lanes(self, monkeypatch, tmp_path):
        entries, aborted, interrupted = self._run(
            monkeypatch, tmp_path, 3, ["time_limit", "completed", "time_limit"], workers=2
        )
        assert aborted is False and interrupted is False
        assert [e["attempt"] for e in entries] == [1, 1, 1]
        assert all(e["slot"] is not None and "slot_wall_seconds" in e for e in entries)


    def test_failed_map_is_recorded_not_requeued(self, monkeypatch, tmp_path):
        entries, aborted, interrupted = self._run(
            monkeypatch,
            tmp_path,
            3,
            ["environment_error", "time_limit", "time_limit"],
            workers=1,
        )
        assert aborted is False and interrupted is False
        # One entry per map, single attempt: failures move on, review mode reruns.
        attempts = sorted((e["map"], e["attempt"]) for e in entries)
        assert attempts == [("m0.yaml", 1), ("m1.yaml", 1), ("m2.yaml", 1)]
        statuses = sorted(e["status"] for e in entries)
        assert statuses == ["environment_error", "time_limit", "time_limit"]

    def test_attempt_base_offsets_review_rerun_counts(self, monkeypatch, tmp_path):
        entries, _, _ = self._run(
            monkeypatch,
            tmp_path,
            2,
            ["time_limit", "time_limit"],
            workers=1,
            attempt_base={"m0.yaml": 2},
        )
        by_map = {e["map"]: e["attempt"] for e in entries}
        assert by_map == {"m0.yaml": 3, "m1.yaml": 1}

    def test_poisoned_lane_is_retired_not_refed_to_the_next_map(
        self, monkeypatch, tmp_path
    ):
        """A lane whose processes survive SIGKILL leaves the pool: the map
        after it is not fed to the wedged lane, and the suite aborts with
        `aborted=True` once no lane is left."""
        entries, aborted, interrupted = self._run(
            monkeypatch, tmp_path, 2, ["time_limit"], workers=1, recycle=False
        )
        assert aborted is True and interrupted is False
        # First map ran and ended normally; its lane then wedged, so the
        # second map never started instead of burning a boot timeout.
        assert [e["map"] for e in entries] == ["m0.yaml"]

    @pytest.mark.parametrize('terminal_status', ['config_error', 'setup_error', 'model_service_error'])
    def test_untyped_config_or_service_error_is_map_local(
        self, monkeypatch, tmp_path, terminal_status
    ):
        entries, aborted, interrupted = self._run(
            monkeypatch,
            tmp_path,
            3,
            [terminal_status, "time_limit", "time_limit"],
            workers=1,
        )
        assert aborted is False and interrupted is False
        by_map = {entry["map"]: entry for entry in entries}
        assert by_map["m0.yaml"]["status"] == terminal_status
        assert all(entry["attempt"] == 1 for entry in entries)
        assert len(entries) == 3

    @pytest.mark.parametrize("category", ["authentication_or_permission", "billing", "request_configuration"])
    def test_shared_service_failure_does_not_launch_pending_maps(self, monkeypatch, tmp_path, category):
        entries, aborted, interrupted = self._run(monkeypatch, tmp_path, 3, [
            {"status": "model_service_error", "error_category": category}, "completed", "completed"])
        assert aborted and not interrupted
        assert len(entries) == 1 and entries[0]["slot_reusable"]
        assert category in json.loads((tmp_path / "timing.json").read_text())["dispatch_stop_reason"]

    @pytest.mark.parametrize("outcome", [
        {"status": "model_service_error", "error_category": "transport_timeout"},
        {"status": "model_service_error", "error_category": "provider_refusal"},
    ])
    def test_exhausted_recovery_refills_next_map_without_rerunning_failed_map(self, monkeypatch, tmp_path, outcome):
        entries, aborted, interrupted = self._run(monkeypatch, tmp_path, 3, [outcome, "completed", "completed"])
        assert not aborted and not interrupted and len(entries) == 3
        assert len({e["map"] for e in entries}) == 3
        assert all(e["slot_reusable"] and e["attempt"] == 1 for e in entries)

    def test_cleanup_failure_gets_bounded_retry_before_slot_reuse(self, monkeypatch, tmp_path):
        self._install(monkeypatch, 1, ["environment_error", "completed"])
        attempts = iter([False, True, True])
        monkeypatch.setattr(scheduler, "recycle_slot", lambda *a, **k: next(attempts))
        entries, aborted, interrupted = self._execute(tmp_path, 2, gpu_ids=[0])
        assert not aborted and not interrupted
        assert [e["cleanup_attempts"] for e in entries] == [2, 1]
        assert [e["gpu"] for e in entries] == [0, 0]
        assert entries[0]["slot"] == entries[1]["slot"]

    @pytest.mark.parametrize("local_failure", ["environment_error", "worker_crash"])
    def test_failed_lane_refills_same_gpu_while_other_map_is_still_running(self, monkeypatch, tmp_path, local_failure):
        import threading
        self._install(monkeypatch, 2, [])
        both_started = threading.Barrier(2)
        replacement_started = threading.Event()
        assigned = {}

        def drain(proc, q, timeout_s, job):
            assigned[job.map_name] = (job.rank, job.gpu)
            if job.map_name in {"m0.yaml", "m1.yaml"}:
                both_started.wait(timeout=5)
            if job.map_name == "m0.yaml" and local_failure == "worker_crash":
                raise BrokenPipeError("dead worker transport")
            if job.map_name == "m1.yaml":
                assert replacement_started.wait(timeout=5), "refill waited for slow map"
            elif job.map_name == "m2.yaml":
                replacement_started.set()
            return {"map": job.map_name, "config": Path(job.config_path).name,
                    "status": "environment_error" if job.map_name == "m0.yaml" else "completed"}

        monkeypatch.setattr(scheduler, "_drain_result", drain)
        entries, aborted, interrupted = self._execute(tmp_path, 3, workers=2, gpu_ids=[0, 1])
        assert not aborted and not interrupted and len(entries) == 3
        assert replacement_started.is_set()
        assert assigned["m2.yaml"] == assigned["m0.yaml"]
        assert assigned["m1.yaml"][0] != assigned["m0.yaml"][0]
        assert next(e for e in entries if e["map"] == "m1.yaml")["status"] == "completed"

    def test_quarantined_lane_does_not_stop_healthy_lane(self, monkeypatch, tmp_path):
        self._install(monkeypatch, 2, ["completed"] * 5)
        monkeypatch.setattr(scheduler, "recycle_slot", lambda folder, display, **k: display != 200)
        entries, aborted, interrupted = self._execute(tmp_path, 5, workers=2, gpu_ids=[0, 1])
        assert aborted and not interrupted  # Nonzero exit explicitly reports degraded capacity.
        assert len(entries) == 5
        assert sum(not e["slot_reusable"] for e in entries) == 1
        capacity = json.loads((tmp_path / "timing.json").read_text())["capacity"]
        assert capacity["target_lanes"] == 2 and capacity["usable_lanes"] == 1
        assert capacity["quarantined_slots"] == [{"slot": 0, "gpu": 0, "display": 200}]

    @pytest.mark.parametrize("failure", ["shared_api", "start_record", "finish_record"])
    def test_shared_failure_drains_healthy_active_map(self, monkeypatch, tmp_path, failure):
        import threading
        self._install(monkeypatch, 2, [])
        healthy_started = threading.Event()
        dispatch_recorded = threading.Event()
        finished = []
        original_add = TimingLog.add

        def add(log, entry, elapsed):
            original_add(log, entry, elapsed)
            if entry["map"] == "m0.yaml":
                dispatch_recorded.set()

        monkeypatch.setattr(TimingLog, "add", add)

        def start(name, pid):
            if failure == "start_record" and name == "m0.yaml":
                assert healthy_started.wait(timeout=5)
                raise OSError("owner record failed")

        def finish(entry):
            finished.append(entry["map"])
            if failure == "finish_record" and entry["map"] == "m0.yaml":
                raise OSError("attempt record failed")

        def drain(proc, q, timeout_s, job):
            if job.map_name == "m1.yaml":
                healthy_started.set()
                assert dispatch_recorded.wait(timeout=5)
            else:
                assert healthy_started.wait(timeout=5)
            entry = {"map": job.map_name, "config": Path(job.config_path).name, "status": "completed"}
            if job.map_name == "m0.yaml" and failure == "shared_api":
                entry.update(status="model_service_error", error_category="billing")
            return entry

        monkeypatch.setattr(scheduler, "_drain_result", drain)
        # Ending a completed worker is normal cleanup. Killing all active
        # workers would turn a drain into a destructive batch abort.
        monkeypatch.setattr(scheduler, "_kill_live", lambda *a: pytest.fail("shared failure killed healthy maps"))
        entries, aborted, interrupted = self._execute(tmp_path, 4, workers=2,
                                                     on_job_start=start, on_job_finish=finish)
        assert aborted and not interrupted
        assert sorted(e["map"] for e in entries) == ["m0.yaml", "m1.yaml"]
        assert next(e for e in entries if e["map"] == "m1.yaml")["status"] == "completed"

    def test_repeated_untyped_agent_errors_do_not_infer_shared_failure(
        self, monkeypatch, tmp_path
    ):
        entries, aborted, interrupted = self._run(
            monkeypatch,
            tmp_path,
            3,
            ["agent_error", "agent_error", "agent_error"],
            workers=1,
        )
        assert aborted is False and interrupted is False
        assert len(entries) == 3
        assert all(entry["status"] == "agent_error" for entry in entries)
        assert all(entry["attempt"] == 1 for entry in entries)  # never requeued
        assert {entry["map"] for entry in entries} <= {"m0.yaml", "m1.yaml", "m2.yaml"}



class TestTimingLogResume:
    def test_resume_appends_and_keeps_history(self, tmp_path):
        path = tmp_path / "timing_s.json"
        log = TimingLog.create(path, suite="s", arm="parallel", workers=5)
        log.add({"map": "a.yaml", "status": "time_limit"}, 10.0)
        log.finish(10.0, complete=True)

        resumed = TimingLog.resume(path, suite="s", arm="parallel", workers=2)
        assert len(resumed.payload["runs"]) == 1
        assert resumed.payload["complete"] is False
        assert resumed.payload["workers"] == 2
        resumed.add({"map": "b.yaml", "status": "time_limit"}, 5.0)
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert [r["map"] for r in payload["runs"]] == ["a.yaml", "b.yaml"]

    def test_resume_fresh_when_file_absent_or_broken(self, tmp_path):
        fresh = TimingLog.resume(tmp_path / "nope.json", suite="s", arm="parallel", workers=1)
        assert fresh.payload["runs"] == []
        broken = tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        fresh = TimingLog.resume(broken, suite="s", arm="parallel", workers=1)
        assert fresh.payload["runs"] == []



class TestParseGpuSpec:
    def test_comma_list_and_ranges(self):
        assert suite_config.parse_gpu_spec("0,1,2,3") == [0, 1, 2, 3]
        assert suite_config.parse_gpu_spec("4-7") == [4, 5, 6, 7]
        assert suite_config.parse_gpu_spec("0-3,7") == [0, 1, 2, 3, 7]

    def test_duplicates_dropped_order_preserved(self):
        assert suite_config.parse_gpu_spec("1,0,1") == [1, 0]

    def test_whitespace_tolerated(self):
        assert suite_config.parse_gpu_spec(" 0 , 1 ") == [0, 1]

    def test_invalid_token_rejected(self):
        for spec in ("x", "0,x", "4-", "-3", "3-1", "", ","):
            with pytest.raises(ValueError):
                suite_config.parse_gpu_spec(spec)



class TestCheckGpusAvailable:
    def _fake_smgi(self, monkeypatch, stdout, returncode=0):
        monkeypatch.setattr(scheduler.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
        monkeypatch.setattr(
            scheduler.subprocess,
            "run",
            lambda args, **kw: SimpleNamespace(returncode=returncode, stdout=stdout),
        )

    def test_problem_when_id_exceeds_host_gpu_count(self, monkeypatch):
        self._fake_smgi(monkeypatch, "GPU 0: A\nGPU 1: A\n")
        problem = scheduler._check_gpus_available([0, 2])
        assert problem is not None and "only 2 GPU" in problem

    def test_ok_when_all_ids_exist(self, monkeypatch):
        self._fake_smgi(monkeypatch, "GPU 0: A\nGPU 1: A\n")
        assert scheduler._check_gpus_available([0, 1]) is None

    def test_no_nvidia_smi_skips_check(self, monkeypatch):
        monkeypatch.setattr(scheduler.shutil, "which", lambda name: None)
        assert scheduler._check_gpus_available([42]) is None

    def test_none_ids_is_noop(self, monkeypatch):
        monkeypatch.setattr(scheduler.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
        assert scheduler._check_gpus_available(None) is None



@pytest.mark.parametrize("tool", ["pkill", "pgrep"])
@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_cleanup_errors_keep_locks(tmp_path, monkeypatch, tool, failure):
    lock = tmp_path / ".X101-lock"
    lock.write_text("occupied", encoding="utf-8")
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        assert args[-2] == "--"
        assert kwargs["timeout"] > 0
        if args[0] == tool:
            if failure == "timeout":
                raise scheduler.subprocess.TimeoutExpired(args, kwargs["timeout"])
            return SimpleNamespace(returncode=2, stdout="")
        return SimpleNamespace(returncode=0 if args[0] == "pkill" else 1, stdout="")

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)
    assert not scheduler.recycle_slot(None, 101, netconport=12001, x_lock_root=tmp_path)
    assert lock.exists()
    assert calls



def test_termination_never_kills_inherited_group(monkeypatch):
    calls = []
    proc = SimpleNamespace(pid=123, is_alive=lambda: True, terminate=lambda: calls.append("terminate"))
    monkeypatch.setattr(scheduler.os, "getpgid", lambda pid: 777, raising=False)
    monkeypatch.setattr(scheduler.os, "getpgrp", lambda: 777, raising=False)
    monkeypatch.setattr(scheduler.os, "killpg", lambda *a: calls.append("killpg"), raising=False)
    scheduler._terminate_worker(proc)
    assert calls == ["terminate"]


def test_termination_never_signals_pid_of_reaped_worker(monkeypatch):
    proc = SimpleNamespace(pid=123, is_alive=lambda: False)
    monkeypatch.setattr(scheduler.os, "getpgid",
                        lambda pid: pytest.fail("dead worker PID may now belong to someone else"), raising=False)
    scheduler._terminate_worker(proc)



def test_isolation_failure_never_runs_job(monkeypatch):
    import queue
    import threading
    ready = threading.Event()
    result = queue.Queue()
    job = SuiteJob("config.yaml", "a.yaml", 0, 100, 12000, 13000)
    def fail():
        raise OSError("setsid failed")
    monkeypatch.setattr(scheduler.os, "setsid", fail, raising=False)
    monkeypatch.setattr(scheduler, "_run_job", lambda job: pytest.fail("unsafe worker ran"))
    scheduler._run_job_entrypoint(job, result, ready)
    assert not ready.is_set()
    assert "setsid failed" in result.get_nowait()["error"]



@pytest.mark.parametrize("failure", ["drain", "timing", "start", "recycle", "ready"])
def test_failure_scope_controls_remaining_work(tmp_path, monkeypatch, failure):
    fixture = TestDynamicSuite()
    fixture._install(monkeypatch, 1, ["time_limit"])
    timing = TimingLog.create(tmp_path / "timing.json", suite="fail", arm="parallel", workers=1)
    ctx = scheduler._spawn_context()
    started = []
    original_process = ctx.Process
    def process(*args, **kwargs):
        proc = original_process(*args, **kwargs)
        def start():
            started.append(proc.pid)
            if failure == "start":
                raise OSError("start failed")
        proc.start = start
        return proc
    ctx.Process = process
    if failure == "ready":
        import threading
        ctx.Event = threading.Event
    monkeypatch.setattr(scheduler, "_spawn_context", lambda: ctx)
    def fail(*args, **kwargs):
        raise OSError("injected failure")
    if failure == "drain":
        monkeypatch.setattr(scheduler, "_drain_result", fail)
    if failure == "timing":
        monkeypatch.setattr(timing, "add", fail)
    if failure == "recycle":
        monkeypatch.setattr(scheduler, "recycle_slot", fail)
    entries, aborted, interrupted = scheduler.run_dynamic_suite(
        [tmp_path / f"map_{i}.yaml" for i in range(4)],
        [f"map_{i}.yaml" for i in range(4)], workers=1, job_timeout_s=1,
        game_folder=None, output_dir=tmp_path, timing=timing,
        display_base=100, console_port_base=12000, vnc_port_base=13000,
    )
    assert not interrupted
    if failure == "timing":
        assert aborted and len(started) == 1 and len(entries) == 1
        assert "driver_error" in timing.payload
    elif failure == "recycle":
        assert aborted and len(started) == 1 and len(entries) == 1
        assert timing.payload["capacity"]["usable_lanes"] == 0
        assert entries[0]["cleanup_attempts"] == scheduler.SLOT_CLEANUP_ATTEMPTS
    else:
        assert not aborted and len(started) == 4 and len(entries) == 4
        assert all(e["status"] == "worker_error" and e["slot_reusable"] for e in entries)



@pytest.mark.parametrize("paths,names", [([], []), ([Path("a.yaml")], [])])
def test_scheduler_rejects_empty_or_mismatched_workloads(tmp_path, paths, names):
    with pytest.raises(ValueError, match="nonempty, equally sized"):
        scheduler.run_dynamic_suite(paths, names, workers=1, job_timeout_s=1,
            game_folder=None, output_dir=tmp_path, timing=None,
            display_base=100, console_port_base=12000, vnc_port_base=13000)



def test_worker_ready_precedes_runtime_start(monkeypatch):
    import queue
    import threading
    ready = threading.Event()
    result = queue.Queue()
    job = SuiteJob("config.yaml", "a.yaml", 0, 100, 12000, 13000)
    monkeypatch.setattr(scheduler.os, "setsid", lambda: None, raising=False)
    def run(job):
        assert ready.is_set()
        return {"status": "completed"}
    monkeypatch.setattr(scheduler, "_run_job", run)
    scheduler._run_job_entrypoint(job, result, ready)
    assert result.get_nowait()["status"] == "completed"



def test_driver_failure_preserves_other_active_lane_result(tmp_path, monkeypatch):
    import threading
    fixture = TestDynamicSuite()
    fixture._install(monkeypatch, 2, ["time_limit"])
    barrier = threading.Barrier(2)
    stopped = threading.Event()
    timing = TimingLog.create(tmp_path / "timing.json", suite="s", arm="parallel", workers=2)
    started = []
    def drain(proc, q, timeout, job):
        started.append(job.map_name)
        barrier.wait(timeout=3)
        if job.map_name == "b.yaml":
            assert stopped.wait(timeout=3)
        return {"map": job.map_name, "config": Path(job.config_path).name,
                "status": "time_limit", "run_end_present": True}
    monkeypatch.setattr(scheduler, "_drain_result", drain)
    monkeypatch.setattr(scheduler, "_kill_live", lambda *a: pytest.fail("timing failure killed healthy map"))
    def fail(*a):
        stopped.set()
        raise OSError("timing disk full")
    monkeypatch.setattr(timing, "add", fail)
    entries, aborted, interrupted = scheduler.run_dynamic_suite(
        [tmp_path / f"{i}.yaml" for i in range(3)], ["a.yaml", "b.yaml", "c.yaml"],
        workers=2, job_timeout_s=10, game_folder=None, output_dir=tmp_path,
        timing=timing, display_base=100, console_port_base=12000, vnc_port_base=13000)
    assert aborted and not interrupted
    assert sorted(started) == ["a.yaml", "b.yaml"]
    assert sorted(entry["map"] for entry in entries) == ["a.yaml", "b.yaml"]



def test_keyboard_interrupt_stops_dispatch_and_closes_pool(tmp_path, monkeypatch):
    fixture = TestDynamicSuite()
    fixture._install(monkeypatch, 1, ["time_limit"])
    timing = TimingLog.create(tmp_path / "timing.json", suite="s", arm="parallel", workers=1)
    attempts = []
    def interrupt(proc, q, timeout, job):
        attempts.append(job.map_name)
        raise KeyboardInterrupt()
    monkeypatch.setattr(scheduler, "_drain_result", interrupt)
    entries, aborted, interrupted = scheduler.run_dynamic_suite(
        [tmp_path / f"{i}.yaml" for i in range(3)], ["a.yaml", "b.yaml", "c.yaml"],
        workers=1, job_timeout_s=10, game_folder=None, output_dir=tmp_path,
        timing=timing, display_base=100, console_port_base=12000, vnc_port_base=13000)
    assert interrupted
    assert attempts == ["a.yaml"]
    assert entries == []
