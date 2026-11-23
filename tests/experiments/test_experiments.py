from __future__ import annotations

import json
from pathlib import Path

import pytest

import pbench.experiments.registry as experiments
from pbench.experiments import results
from pbench.cli import experiments as cli

ROW_KEYS = {"id", "name", "host", "created_at", "purpose"}


def _make_experiment(runs_root: Path, name: str, created_at: str, *, purpose: str = "") -> Path:
    suite = runs_root / name
    suite.mkdir(parents=True)
    experiments.write_meta(
        suite,
        {
            "batch_version": 1,
            "id": name,
            "created_at": created_at,
            "purpose": purpose or None,
            "host": "test-host",
            "data_root": None,
            "maps": [
                {"config": "map_00.yaml", "map": "map_a.yaml", "map_path": "/x/map_a.yaml"},
                {"config": "map_01.yaml", "map": "map_b.yaml", "map_path": "/x/map_b.yaml"},
            ],
        },
    )
    data_dir = experiments.data_dir_for(suite)
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "timing.json").write_text("{}", encoding="utf-8")
    return suite


# ---------------------------------------------------------------------- ids


# ---------------------------------------------------------------- meta + rows


def test_row_is_minimal(tmp_path: Path) -> None:
    suite = _make_experiment(tmp_path / "results", "demo", "2026-10-09T01:00:00", purpose="smoke arm")

    row = experiments.row_for(suite)

    assert set(row) == ROW_KEYS
    assert row == {"id": "demo", "name": None, "host": "test-host", "created_at": "2026-10-09T01:00:00", "purpose": "smoke arm"}


def test_set_purpose_updates_row(tmp_path: Path) -> None:
    suite = _make_experiment(tmp_path / "results", "demo", "2026-10-09T01:00:00")

    experiments.set_purpose(suite, "memory budget sweep, luna high")

    rows = experiments.list_batches(tmp_path / "results")
    assert len(rows) == 1
    assert rows[0]["purpose"] == "memory budget sweep, luna high"


def test_update_meta_merges_fields(tmp_path: Path) -> None:
    suite = _make_experiment(tmp_path / "results", "demo", "2026-10-09T01:00:00")

    experiments.update_meta(suite, pbench_commit="abc1234")

    meta = experiments.read_meta(suite)
    assert meta["pbench_commit"] == "abc1234"
    assert meta["created_at"] == "2026-10-09T01:00:00"
    assert len(meta["maps"]) == 2


# --------------------------------------------------------------- batch lists


def test_list_reflects_metadata_updates_and_keeps_sort(tmp_path: Path) -> None:
    _make_experiment(tmp_path / "results", "early", "2026-09-01T00:00:00")
    late = _make_experiment(tmp_path / "results", "late", "2026-10-01T00:00:00")
    rows = experiments.list_batches(tmp_path / "results")
    assert [row["id"] for row in rows] == ["early", "late"]

    experiments.set_purpose(late, "rerun after fix")
    rows = experiments.list_batches(tmp_path / "results")
    assert len(rows) == 2
    assert rows[1]["purpose"] == "rerun after fix"
    assert not (late.parent / "index.jsonl").exists()


def test_list_ignores_directories_without_records(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    _make_experiment(tmp_path, "demo", "2026-09-01T00:00:00")
    assert [row["id"] for row in experiments.list_batches(tmp_path)] == ["demo"]


# -------------------------------------------------------------- data lookup


def test_selected_run_dirs_uses_recorded_archive_root(tmp_path: Path) -> None:
    import shutil
    from tests.support.batch import make_batch, make_attempt
    suite, meta = make_batch(tmp_path, 1)
    _, run = make_attempt(suite, meta, 0)
    archive = tmp_path / "archive" / "demo"
    archive.parent.mkdir()
    shutil.move(str(experiments.data_dir_for(suite)), str(archive))
    experiments.update_meta(suite, data_root=str(archive))
    assert results.selected_run_dirs(suite) == [(archive / "maps/map_0/attempt-001").resolve()]


# -------------------------------------------------------------- evaluate CLI


@pytest.mark.parametrize("argument", ["id", "relative", "absolute"])
@pytest.mark.parametrize("root_option", ["default", "before", "after"])
def test_evaluate_cli_resolves_ids_and_paths(
    tmp_path: Path, monkeypatch, argument: str, root_option: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    runs_root = tmp_path / ("results" if root_option == "default" else "custom-runs")
    suite = _make_experiment(runs_root, "demo", "2026-10-19T00:00:00")
    evaluated = []
    monkeypatch.setattr(cli, "evaluate_batch", lambda path: evaluated.append(path.resolve()))
    value = {"id": "demo", "relative": f"{runs_root.name}/demo", "absolute": str(suite)}[argument]
    options = ["--results-root", str(runs_root)]
    argv = ["evaluate", value]
    if root_option == "before":
        argv = options + argv
    elif root_option == "after":
        argv += options

    cli.main(argv)

    assert evaluated == [suite]


def test_evaluate_cli_prefers_existing_directory(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    local = _make_experiment(tmp_path, "demo", "2026-10-19T00:00:00")
    _make_experiment(tmp_path / "results", "demo", "2026-10-19T00:00:00")
    evaluated = []
    monkeypatch.setattr(cli, "evaluate_batch", lambda path: evaluated.append(path.resolve()))

    cli.main(["evaluate", "demo", "results/demo"])

    assert evaluated == [local, tmp_path / "results/demo"]


def test_evaluate_cli_rejects_missing_directory_before_evaluating(
    tmp_path: Path, monkeypatch, capsys,
) -> None:
    monkeypatch.chdir(tmp_path)
    _make_experiment(tmp_path / "results", "demo", "2026-10-19T00:00:00")
    evaluated = []
    monkeypatch.setattr(cli, "evaluate_batch", evaluated.append)

    with pytest.raises(SystemExit) as error:
        cli.main(["evaluate", "demo", "missing"])

    assert error.value.code == 2
    assert "experiment directory not found:" in capsys.readouterr().err
    assert evaluated == []


def test_results_cli_hint_includes_id_and_custom_runs_root(tmp_path: Path) -> None:
    runs_root = tmp_path / "custom runs"

    with pytest.raises(SystemExit) as error:
        cli.main(["results", "demo", "--results-root", str(runs_root)])

    assert (
        f'python -m pbench.cli.experiments evaluate demo --results-root "{runs_root}"'
        in str(error.value)
    )


# ------------------------------------------------------------- results table


def test_results_table_prints_flat_rows(capsys) -> None:
    cli.print_results_table(
        [
            {
                "map": "a/1",
                "status": "time_limit",
                "completed": False,
                "progress_max": 0.3333,
                "progress_raw": "1/3",
                "decisions": 20,
                "model_calls": 20,
                "wall_s": 153.4,
            }
        ]
    )
    out = capsys.readouterr().out
    assert "map" in out and "a/1" in out and "time_limit" in out and "0.333" in out


def test_rename_preserves_historical_id_and_data(tmp_path):
    suite = _make_experiment(tmp_path / "results", "historical-name", "2026-10-09")
    before = experiments.read_meta(suite)
    cli.main(["rename", "historical-name", "new label", "--results-root", str(suite.parent)])
    after = experiments.read_meta(suite)
    assert after == {**before, "name": "new label"}
    assert experiments.data_dir_for(suite).is_dir()
    assert experiments.row_for(suite)["name"] == "new label"
