"""Staged invocations retain the full frozen batch and resume only unfinished maps."""
import json

import pytest
import yaml

from pbench.cli.run_suite import parse_args
from pbench.experiments import batch
from pbench.experiments.registry import data_dir_for
from tests.support.batch import make_batch


@pytest.mark.parametrize("value", ["0", "-1"])
def test_invalid_maps_per_run_rejected_before_batch_creation(tmp_path, value):
    args = parse_args(["--track", "main", "--harness", "pbench_baseline_harness",
                       "--model", "random", "--results-root", str(tmp_path), "--appoint-map-number", value])
    with pytest.raises(ValueError, match="--appoint-map-number must be positive"):
        batch.run_batch(args, resume=False, supplied=[])
    assert not list(tmp_path.iterdir())


def test_staged_resume_retries_failures_and_retains_full_plan(tmp_path, monkeypatch):
    import pbench.experiments.scheduler as scheduler
    import pbench.experiments.results as results

    directory, meta = make_batch(tmp_path, 4)
    original = (directory / "experiment.json").read_bytes()
    template = meta["config"]
    maps = [tmp_path / item["map"] for item in meta["maps"]]
    valid, calls, evaluated = set(), [], []

    def scan(*args, **kwargs):
        return {"complete": len(valid) == 4, "counts": {"valid": len(valid), "pending": 4-len(valid)},
                "maps": [{"map": p.name, "state": "valid" if p.name in valid else "pending"} for p in maps]}

    monkeypatch.setattr(batch, "verify_resume", lambda *a, **kw: (template, maps))
    monkeypatch.setattr(batch, "scan_batch", scan)
    monkeypatch.setattr(scheduler, "preflight", lambda *a, **kw: [])
    monkeypatch.setattr(results, "evaluate_batch", lambda *a, **kw: evaluated.append(kw))

    def run(configs, names, **kwargs):
        calls.append(list(names))
        # The first invocation deliberately leaves one failed map.
        valid.update(names[1:] if len(calls) == 1 else names)
        return [], False, False

    monkeypatch.setattr(scheduler, "run_dynamic_suite", run)

    def invoke(limit=None):
        argv = ["demo", "--results-root", str(directory.parent), "--seed", "42",
                "--runtime-config", str(tmp_path / "runtime.yaml")]
        if limit is not None:
            argv += ["--appoint-map-number", str(limit)]
        return batch.run_batch(parse_args(argv, resume=True), resume=True, supplied=["resume", *argv])

    assert invoke(2) == 1  # An actual failure is not a successful planned stop.
    first = list(calls[-1])
    assert len(first) == 2 and len(set(first)) == 2
    untouched = [p.name for p in maps if p.name not in first]
    assert not (data_dir_for(directory) / "maps" / maps[[p.name for p in maps].index(untouched[0])].stem).exists()
    assert invoke(2) == 0  # Successful stage; whole batch is still incomplete.
    assert len(calls[-1]) == 2
    assert first[1] not in calls[-1]
    assert evaluated == [{'allow_partial': True}, {'allow_partial': True}]
    assert set(calls[-1]) <= {p.name for p in maps} - {first[1]}
    assert invoke() == 0  # Omitting the cap finishes all remaining maps.
    assert len(calls[-1]) == 1
    assert valid == {p.name for p in maps}
    assert evaluated == [{'allow_partial': True}, {'allow_partial': True}, {}]
    assert (directory / "experiment.json").read_bytes() == original
    timing = json.loads((data_dir_for(directory) / "timing.json").read_text())
    assert [x["appoint_map_number"] for x in timing["invocations"]] == [2, 2, None]


@pytest.mark.parametrize("explicit_list", [False, True])
def test_staged_creation_dry_run_freezes_all_maps(tmp_path, capsys, explicit_list):
    listing = tmp_path / "maps.yaml"
    listing.write_text(yaml.safe_dump([p.name for p in sorted(batch.SPECS_DIR.glob("*.yaml"))[:4]]), encoding="utf-8")
    args = parse_args((["--appoint-map-list", str(listing)] if explicit_list else []) + ["--track", "main", "--harness", "pbench_baseline_harness",
                       "--model", "random", "--seed", "42",
                       "--results-root", str(tmp_path), "--dry-run"] + ([] if explicit_list else ["--appoint-map-number", "2"]))
    assert batch.run_batch(args, resume=False, supplied=[]) == 0
    payload = json.loads(capsys.readouterr().out)
    meta = json.loads((tmp_path / payload["batch_id"] / "experiment.json").read_text())
    directory = tmp_path / payload["batch_id"]
    assert not (directory / "maps").exists()
    assert not list(directory.rglob("*.yaml"))
    assert [p.resolve() for p in batch.verify_resume(directory, meta)[1]] == [
        batch.SPECS_DIR / item["map"] for item in meta["maps"]]
    assert payload["maps"] == len(meta["maps"]) == (4 if explicit_list else len(list(batch.SPECS_DIR.glob("*.yaml"))))
    import random
    assert payload["scheduled_maps"] == ([m["map"] for m in meta["maps"]] if explicit_list else random.Random(42).sample(sorted(m["map"] for m in meta["maps"]), 2))
    assert "appoint_map_number" not in meta  # Invocation control is not a scientific condition.


def test_sampling_uses_seed_and_only_current_unfinished_pool():
    meta = {"maps": [{"map": f"map_{i}.yaml"} for i in range(20)]}
    state = {"maps": [{"map": m["map"], "state": "valid" if i < 5 else "error"}
                      for i, m in enumerate(meta["maps"])]}
    a = batch.sample_unfinished_maps(meta, state, 6, 42)
    assert a == batch.sample_unfinished_maps(meta, state, 6, 42)
    assert a != batch.sample_unfinished_maps(meta, state, 6, 43)
    assert len(set(a)) == 6
    assert not set(a) & {f"map_{i}.yaml" for i in range(5)}
    assert len(batch.sample_unfinished_maps(meta, state, 100, 42)) == 15
    assert len(batch.sample_unfinished_maps(meta, state, None, 42)) == 15
    for row in state["maps"]:
        if row["map"] in a:
            row["state"] = "valid"
    assert not set(a) & set(batch.sample_unfinished_maps(meta, state, 6, 42))


@pytest.mark.parametrize("flag", ["-n", "--n", "--n-maps", "--max-maps", "--maps-per-run", "--map-list"])
def test_removed_count_flags_are_rejected(flag):
    with pytest.raises(SystemExit) as stopped:
        parse_args(["--track", "main", "--harness", "pbench_baseline_harness", "--model", "random", flag, "2"])
    assert stopped.value.code == 2


@pytest.mark.parametrize("resume", [False, True])
def test_appointed_modes_are_mutually_exclusive(resume):
    argv = ["demo"] if resume else ["--track", "main", "--harness", "pbench_baseline_harness", "--model", "random"]
    with pytest.raises(SystemExit) as stopped:
        parse_args(argv + ["--appoint-map-list", "maps.yaml", "--appoint-map-number", "2"], resume=resume)
    assert stopped.value.code == 2


def test_explicit_list_preserves_order_skips_valid_and_rejects_outside_batch(tmp_path):
    meta = {"maps": [{"map": f"map_{i}.yaml"} for i in range(4)]}
    state = {"maps": [{"map": m["map"], "state": "valid" if i == 1 else "error"}
                      for i, m in enumerate(meta["maps"])]}
    listing = tmp_path / "chosen.yaml"
    listing.write_text(yaml.safe_dump(["map_3.yaml", "map_1.yaml", "map_0.yaml"]), encoding="utf-8")
    assert batch.sample_unfinished_maps(meta, state, None, 42, listing) == ["map_3.yaml", "map_0.yaml"]
    assert batch.sample_unfinished_maps(meta, state, None, 43, listing) == ["map_3.yaml", "map_0.yaml"]
    listing.write_text("- outside.yaml", encoding="utf-8")
    with pytest.raises(ValueError, match="outside the frozen batch"):
        batch.sample_unfinished_maps(meta, state, None, 42, listing)
    listing.write_text("- map_0.yaml\n- map_0.yaml", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        batch.sample_unfinished_maps(meta, state, None, 42, listing)


def test_resume_explicit_list_selects_within_original_batch(tmp_path, monkeypatch, capsys):
    from tests.support.batch import make_attempt
    directory, meta = make_batch(tmp_path, 3)
    make_attempt(directory, meta, 0)
    template = meta["config"]
    monkeypatch.setattr(batch, "verify_resume", lambda *a, **kw: (
        template, [tmp_path / m["map"] for m in meta["maps"]]))
    listing = tmp_path / "chosen.yaml"
    listing.write_text("- map_2.yaml\n- map_0.yaml", encoding="utf-8")
    original = (directory / "experiment.json").read_bytes()
    args = parse_args(["demo", "--results-root", str(directory.parent),
                       "--appoint-map-list", str(listing), "--dry-run"], resume=True)
    assert batch.run_batch(args, resume=True, supplied=[]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["maps"] == 3
    assert output["scheduled_maps"] == ["map_2.yaml"]
    assert (directory / "experiment.json").read_bytes() == original
