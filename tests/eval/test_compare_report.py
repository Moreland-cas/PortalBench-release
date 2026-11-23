"""Multi-batch overlays preserve audited cohorts, provenance and curve horizons."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from pbench.cli.experiments import main
from pbench.eval.compare_report import comparison_payload, resolve_snapshot
from pbench.eval.refresh_report import embedded_payload


def snapshot(batch_id, *, partial=False, budget=300):
    return {"id": batch_id, "complete": not partial, "partial": partial,
            "coverage": {"planned": 128 if partial else 1, "valid": 1},
            "snapshot_at": "2026-10-24T00:00:00+00:00",
            "experiment": {"run": {"time_limit_seconds": budget, "max_interactions": budget, "count_agent_time": False},
                           "agent": {"settings": {"model": {"name": "model/" + batch_id}}}},
            "scoring": {"version": 1},
            "runs": [{"map": "map-a", "run_id": batch_id + "-run", "completed": False,
                      "progress_total": 3, "progress_prefix": 1, "progress_max": 1 / 3,
                      "provenance": {"map_file_sha256": "same-map-content", "benchmark_profile": "p", "agent_protocol_version": 1}}],
            "summary": {"integrity": {"complete": True}, "task": {"n": 1, "success_count": 0, "success_rate": 0},
                        "usage": {"n": 1, "reported_cost_usd": .1, "cost_usd_total": .1},
                        "progress": {"aggregation": "milestone_weighted_v1", "final_progress": 1 / 3,
                                     "curve": {"times": [0, 10, budget], "mean": [0, 1 / 3, 1 / 3], "complete": True}}}}


def test_overlay_keeps_independent_budgets_and_does_not_mutate_scores():
    inputs = [snapshot("first", budget=300), snapshot("second", budget=600)]
    original = deepcopy(inputs)
    report = comparison_payload(inputs)
    assert inputs == original
    batches = report["_report"]["comparison"]["batches"]
    assert [batch["curves"]["progress_time"]["rows"][-1]["t"] for batch in batches] == [300, 600]
    assert [batch["budget_seconds"] for batch in batches] == [300, 600]
    assert report["_report"]["comparison"]["maps"] == ["map-a"]
    assert report["_report"]["kind"] == "comparison"


@pytest.mark.parametrize("change", ["map", "denominator", "profile", "protocol", "scoring", "clock", "audit"])
def test_incompatible_comparison_is_rejected(change):
    first, second = snapshot("first"), snapshot("second")
    row = second["runs"][0]
    if change == "map":
        row["map"] = "other-map"
    elif change == "denominator":
        row["progress_total"] = 5
    elif change == "profile":
        row["provenance"]["benchmark_profile"] = "other"
    elif change == "protocol":
        row["provenance"]["agent_protocol_version"] = 2
    elif change == "scoring":
        second["summary"]["progress"]["aggregation"] = "other-scoring-version"
    elif change == "clock":
        second["experiment"]["run"]["count_agent_time"] = True
    elif change == "audit":
        second["summary"]["integrity"]["complete"] = False
    with pytest.raises(ValueError):
        comparison_payload([first, second])


def test_partial_comparisons_are_explicit_and_duplicate_ids_are_rejected():
    inputs = [snapshot("first", partial=True), snapshot("second", partial=True)]
    with pytest.raises(ValueError, match="allow-partial"):
        comparison_payload(inputs)
    result = comparison_payload(inputs, allow_partial=True)
    assert all(batch["partial"] for batch in result["_report"]["comparison"]["batches"])
    with pytest.raises(ValueError, match="Duplicate"):
        comparison_payload([inputs[0], inputs[0]], allow_partial=True)


def save_snapshot(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_resolve_ids_from_registry_and_archives_without_a_separate_index(tmp_path):
    root = tmp_path / "results"
    current = save_snapshot(root / "first/results.json", snapshot("first"))
    archive = save_snapshot(tmp_path / "artifacts/run/row01/partial-results.json", snapshot("second", partial=True))
    assert resolve_snapshot("first", root) == current
    assert resolve_snapshot("second", root, archive_root=tmp_path / "artifacts", allow_partial=True) == archive
    with pytest.raises(ValueError, match="allow-partial"):
        resolve_snapshot("second", root, archive_root=tmp_path / "artifacts")
    save_snapshot(tmp_path / "artifacts/other/row02/partial-results.json", snapshot("second", partial=True, budget=600))
    with pytest.raises(ValueError, match="Multiple different"):
        resolve_snapshot("second", root, archive_root=tmp_path / "artifacts", allow_partial=True)


def test_cli_accepts_multiple_ids_and_exports_embedded_comparison(tmp_path, capsys):
    root = tmp_path / "results"
    paths = [save_snapshot(root / f"{batch}/results.json", snapshot(batch)) for batch in ("first", "second")]
    originals = [path.read_bytes() for path in paths]
    output = tmp_path / "overlay.html"
    main(["report", "first", "second", "--results-root", str(root), "--output", str(output)])
    assert "Comparison report" in capsys.readouterr().out
    assert embedded_payload(output)["_report"]["comparison"]["batches"][0]["id"] == "first"
    assert [path.read_bytes() for path in paths] == originals
    with pytest.raises(SystemExit, match="at least two"):
        main(["report", "first", "--results-root", str(root)])


def test_comparison_carries_memory_and_behavior_without_replacing_unknowns():
    first, second = snapshot("first"), snapshot("second")
    first["summary"].update({
        "information": {"key_entity_seen_rate": .75, "key_entity_trigger_rate": None},
        "memory": {"n": 1, "n_enabled": 1, "evolution": [
            {"progress": .1, "mean_text_chars": 100, "mean_image_count": 0, "n": 2},
            {"progress": .2, "mean_text_chars": None, "mean_image_count": None, "n": 0}]},
        "penalty": {"totals": {"death_count": {"mean": 0, "count": 1}}}})
    original = deepcopy(first)
    batches = comparison_payload([first, second])["_report"]["comparison"]["batches"]
    charts = batches[0]["behavior_charts"]
    assert charts["information"][0]["rows"][1]["coverage"] is None
    memory = next(chart for chart in charts["memory"] if chart["id"] == "memory_mean_image_count")
    assert [row["mean_image_count"] for row in memory["rows"]] == [0, None]
    assert charts["penalty"][0]["rows"][0]["count"] == 0
    assert batches[1]["behavior_charts"] == {}
    assert first == original
