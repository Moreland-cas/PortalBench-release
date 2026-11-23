"""Difficulty shortcuts select the frozen public partition without broadening scope."""
import json

import pytest
import yaml

from pbench.cli.run_suite import parse_args
from pbench.experiments import batch, composition

CREATE = ["--track", "main", "--harness", "pbench_baseline_harness", "--model", "random"]


@pytest.mark.parametrize("difficulty,count", [("easy", 85), ("medium", 43)])
def test_difficulty_uses_exact_versioned_list_from_any_directory(tmp_path, monkeypatch, difficulty, count):
    monkeypatch.chdir(tmp_path)
    args = parse_args([*CREATE, "--difficulty", difficulty])
    maps, selection = composition.select_maps(batch.SPECS_DIR, n=None, seed=None, map_list=args.appoint_map_list)
    assert [m.name for m in maps] == yaml.safe_load(args.appoint_map_list.read_text(encoding="utf-8"))
    assert len(maps) == count
    assert selection['mode'] == 'list'
    assert args.appoint_map_list.is_absolute()


@pytest.mark.parametrize("difficulty,count", [("easy", 85), ("medium", 43)])
def test_difficulty_dry_run_freezes_selected_scope_and_resumes(tmp_path, capsys, difficulty, count):
    argv = [*CREATE, "--difficulty", difficulty, "--results-root", str(tmp_path), "--dry-run"]
    args = parse_args(argv)
    assert batch.run_batch(args, resume=False, supplied=argv) == 0
    output = json.loads(capsys.readouterr().out)
    directory = tmp_path / output['batch_id']
    original = (directory / 'experiment.json').read_bytes()
    meta = json.loads(original)
    assert output['maps'] == len(output['scheduled_maps']) == count
    assert output['difficulty'] == meta['maps_selection']['difficulty'] == difficulty
    assert output['appoint_map_list'] == meta['maps_selection']['list_name'] == args.appoint_map_list.name
    expected = yaml.safe_load(args.appoint_map_list.read_text(encoding="utf-8"))
    assert [m['map'] for m in meta['maps']] == expected
    # Resume uses its frozen scope when no new selector is supplied.
    resume_argv = [output['batch_id'], "--results-root", str(tmp_path), "--dry-run"]
    assert batch.run_batch(parse_args(resume_argv, resume=True), resume=True, supplied=resume_argv) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed['maps'] == len(resumed['scheduled_maps']) == count
    assert set(resumed['scheduled_maps']) == set(expected)
    # Explicitly selecting the difficulty on resume uses the list's ordering.
    resume_argv += ['--difficulty', difficulty]
    assert batch.run_batch(parse_args(resume_argv, resume=True), resume=True, supplied=resume_argv) == 0
    assert json.loads(capsys.readouterr().out)['scheduled_maps'] == expected
    assert (directory / 'experiment.json').read_bytes() == original


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("other", [["--appoint-map-list", "maps.yaml"], ["--appoint-map-number", "2"]])
def test_difficulty_cannot_be_combined_with_other_map_selectors(resume, other):
    argv = ["demo"] if resume else CREATE
    with pytest.raises(SystemExit) as stopped:
        parse_args([*argv, "--difficulty", "medium", *other], resume=resume)
    assert stopped.value.code == 2


def test_unregistered_hard_fails_before_any_batch_is_created(tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        parse_args([*CREATE, "--difficulty", "hard", "--results-root", str(tmp_path)])
    assert stopped.value.code == 2
    assert 'hard is not available yet' in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_hard_can_be_registered_without_changing_cli(tmp_path, monkeypatch):
    sets = tmp_path / 'map_sets'
    sets.mkdir()
    listing = sets / 'hard22_v1.yaml'
    listing.write_text('- example.yaml\n', encoding='utf-8')
    (sets / 'difficulties.yaml').write_text('hard: hard22_v1.yaml\n', encoding='utf-8')
    monkeypatch.setattr(composition, 'CONFIGS_DIR', tmp_path)
    assert parse_args([*CREATE, '--difficulty', 'hard']).appoint_map_list == listing.resolve()
    listing.unlink()
    with pytest.raises(SystemExit):
        parse_args([*CREATE, '--difficulty', 'hard'])


def test_chinese_alias_and_resume_selector():
    assert parse_args([*CREATE, '--难度', 'medium']).difficulty == 'medium'
    args = parse_args(['demo', '--difficulty', 'easy'], resume=True)
    assert args.appoint_map_list.name == 'easy85_v3.yaml'
