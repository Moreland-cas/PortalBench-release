from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

import pbench.cli.run_baseline as run_baseline
from pbench.experiments.runtime_factory import create_runtime


def _result_payload(capsys):
    out = capsys.readouterr().out
    line = out.strip().splitlines()[-1]
    assert line.startswith("RUN_BASELINE_RESULT ")
    return json.loads(line.removeprefix("RUN_BASELINE_RESULT "))


def _patch_entry(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_baseline", "experiment.yaml"])
    monkeypatch.setattr(
        run_baseline, "load_experiment_config", lambda path: object()
    )


@pytest.mark.parametrize(
    "status",
    [
        "completed",
        "time_limit",
        "decision_limit",
        "model_call_limit",
        "human_stop",
    ],
)
def test_main_exits_zero_for_normal_terminal_statuses(
    monkeypatch, capsys, status
):
    _patch_entry(monkeypatch)
    monkeypatch.setattr(
        run_baseline,
        "run",
        lambda config: (
            {"status": status, "completed": status == "completed", "log_path": "l"},
            None,
        ),
    )

    with pytest.raises(SystemExit) as excinfo:
        run_baseline.main()

    assert excinfo.value.code == 0
    payload = _result_payload(capsys)
    assert payload["status"] == status
    assert payload["log_path"] == "l"


@pytest.mark.parametrize(
    "status,code",
    [
        ("agent_error", 2),
        ("environment_error", 3),
        ("internal_error", 4),
        ("setup_error", 5),
        ("interrupted", 130),
    ],
)
def test_main_maps_failure_statuses_to_exit_codes(
    monkeypatch, capsys, status, code
):
    _patch_entry(monkeypatch)
    monkeypatch.setattr(
        run_baseline,
        "run",
        lambda config: ({"status": status, "log_path": "l"}, RuntimeError("boom")),
    )

    with pytest.raises(SystemExit) as excinfo:
        run_baseline.main()

    assert excinfo.value.code == code
    payload = _result_payload(capsys)
    assert payload["status"] == status
    assert payload["error_type"] == "RuntimeError"
    assert payload["error"] == "boom"


def test_main_reports_config_error_without_traceback(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["run_baseline", "missing.yaml"])

    def broken_load(path):
        raise ValueError("bad yaml structure")

    monkeypatch.setattr(run_baseline, "load_experiment_config", broken_load)

    with pytest.raises(SystemExit) as excinfo:
        run_baseline.main()

    assert excinfo.value.code == run_baseline.EXIT_SETUP_ERROR
    payload = _result_payload(capsys)
    assert payload["status"] == "config_error"
    assert payload["error"] == "bad yaml structure"


def test_main_classifies_summaryless_keyboard_interrupt(monkeypatch, capsys):
    _patch_entry(monkeypatch)
    monkeypatch.setattr(
        run_baseline, "run", lambda config: (None, KeyboardInterrupt())
    )

    with pytest.raises(SystemExit) as excinfo:
        run_baseline.main()

    assert excinfo.value.code == run_baseline.EXIT_INTERRUPTED
    assert _result_payload(capsys)["status"] == "interrupted"


def test_run_returns_exception_and_closes_runtime(monkeypatch):
    class Runtime:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    runtime = Runtime()
    sentinel = RuntimeError("model exploded")

    def fake_create(config, *, dynamic_resources=False):
        assert dynamic_resources is True
        return runtime

    monkeypatch.setattr(run_baseline, "create_runtime", fake_create)
    monkeypatch.setattr(
        run_baseline,
        "run_experiment",
        lambda rt, config: (_ for _ in ()).throw(sentinel),
    )

    summary, exc = run_baseline.run(SimpleNamespace())

    assert exc is sentinel
    assert summary is None
    assert runtime.closed is True


def test_run_surfaces_attached_summary_and_warns_on_close_failure(
    monkeypatch, capsys
):
    class Runtime:
        def close(self):
            raise OSError("console socket broken")

    summary = {"status": "agent_error", "log_path": "l"}

    def interrupted_experiment(rt, config):
        exc = KeyboardInterrupt()
        exc.pbench_run_summary = summary
        raise exc

    monkeypatch.setattr(
        run_baseline,
        "create_runtime",
        lambda config, *, dynamic_resources=False: Runtime(),
    )
    monkeypatch.setattr(run_baseline, "run_experiment", interrupted_experiment)

    result_summary, exc = run_baseline.run(SimpleNamespace())

    assert result_summary is summary
    assert isinstance(exc, KeyboardInterrupt)
    assert "runtime.close() failed" in capsys.readouterr().out


def _write_runtime_yaml(tmp_path, body):
    (tmp_path / "runtime.yaml").write_text(body, encoding="utf-8")
    return SimpleNamespace(runtime_config=tmp_path / "runtime.yaml")


def test_create_runtime_allocates_dynamic_resources(monkeypatch, tmp_path):
    import pbench.env.parallel as parallel
    import pbench.env.runtime as runtime_module

    captured = {}

    class FakePortalRuntime:
        def __init__(self, cfg):
            captured["cfg"] = cfg

    monkeypatch.setattr(runtime_module, "PortalRuntime", FakePortalRuntime)
    slot = parallel.ParallelPortalSlot(
        rank=0,
        xvfb_display_id=123,
        portal_netconport=23456,
        vnc_server_port=13000,
    )
    monkeypatch.setattr(
        parallel, "allocate_parallel_slots", lambda count, **kwargs: (slot,)
    )
    config = _write_runtime_yaml(
        tmp_path,
        "runtime:\n"
        "  display_backend: xvfb\n"
        "  xvfb_display_id: 99\n"
        "  portal_netconport: 5000\n",
    )

    create_runtime(config, dynamic_resources=True)

    assert captured["cfg"].xvfb_display_id == 123
    assert captured["cfg"].portal_netconport == 23456


def test_create_runtime_keeps_yaml_values_without_dynamic_resources(
    monkeypatch, tmp_path
):
    import pbench.env.runtime as runtime_module

    captured = {}

    class FakePortalRuntime:
        def __init__(self, cfg):
            captured["cfg"] = cfg

    monkeypatch.setattr(runtime_module, "PortalRuntime", FakePortalRuntime)
    config = _write_runtime_yaml(
        tmp_path,
        "runtime:\n"
        "  display_backend: xvfb\n"
        "  xvfb_display_id: 99\n"
        "  portal_netconport: 5000\n",
    )

    create_runtime(config)

    assert captured["cfg"].xvfb_display_id == 99
    assert captured["cfg"].portal_netconport == 5000


@pytest.mark.parametrize("nested", [True, False])
def test_game_folder_resolution_agrees_with_preflight_after_relocation(
    tmp_path, monkeypatch, nested
):
    from pbench.experiments.scheduler import read_game_folder
    import pbench.env.runtime as runtime_module

    captured = {}

    def capture(cfg):
        captured["folder"] = cfg.game_folder

    monkeypatch.setattr(runtime_module, "PortalRuntime", capture)
    # Both checkouts contain spaces and are invoked from an unrelated cwd.
    elsewhere = tmp_path / "unrelated"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    for name in ("first checkout", "moved checkout"):
        checkout = tmp_path / name
        config_dir = checkout / "configs"
        config_dir.mkdir(parents=True)
        game = checkout / "Portal 2"
        game.mkdir()
        body = "game_folder: '../Portal 2'\n"
        if nested:
            body = "runtime:\n  " + body
        config = _write_runtime_yaml(config_dir, body)
        create_runtime(config)
        assert captured["folder"] == str(game.resolve())
        assert read_game_folder(config.runtime_config) == captured["folder"]


def test_game_folder_expands_home_and_preserves_absolute_paths(tmp_path):
    from pathlib import Path
    from pbench.paths import resolve_game_folder

    config = tmp_path / "runtime.yaml"
    assert resolve_game_folder("~/Portal 2", config_path=config) == str(
        Path.home() / "Portal 2"
    )
    assert resolve_game_folder(str(tmp_path), config_path=config) == str(tmp_path)
    assert resolve_game_folder(None, config_path=config) is None
