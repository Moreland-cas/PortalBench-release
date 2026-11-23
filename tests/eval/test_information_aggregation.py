"""Coverage weighting, independent trials, missing data and suite persistence."""

import json
from pathlib import Path

import pytest

from pbench.eval.aggregates.information import summarize_information
from pbench.eval.evaluate_multiple import summarize_evaluations
from pbench.eval.evaluate_one import evaluate_memory_run
from pbench.eval.types import RunEvaluation


def _run(seen, trigger, *, run_id="r"):
    return RunEvaluation(run_id, "m", Path("missing/events.json"), {
        "information": {
            "metrics": {"key_entity_seen_count": seen[0],
                        "key_entity_trigger_count": trigger[0]},
            "metadata": {"key_entity_total": seen[1], "key_trigger_total": trigger[1]},
        },
    })


def test_coverage_pools_counts_instead_of_averaging_map_rates():
    summary = summarize_information([_run((1, 2), (1, 1)), _run((3, 10), (1, 3))])
    assert summary["aggregation"] == "pooled_coverage_v1"
    assert summary["key_entity_seen_rate"] == pytest.approx(4 / 12)
    assert summary["key_entity_seen_count"] == 4
    assert summary["key_entity_total"] == 12
    assert summary["key_entity_trigger_rate"] == 0.5
    assert summary["key_entity_trigger_count"] == 2
    assert summary["key_trigger_total"] == 4


def test_zero_hit_trials_keep_their_denominators_and_are_not_merged():
    summary = summarize_information([
        _run((2, 2), (1, 1), run_id="trial0"),
        _run((0, 2), (0, 1), run_id="trial1"),
    ])
    assert summary["n"] == 2
    assert summary["key_entity_seen_rate"] == summary["key_entity_trigger_rate"] == 0.5
    assert summary["key_entity_total"] == 4
    assert summary["coverage"]["seen"]["n"] == 2


def test_empty_annotations_and_missing_metrics_are_distinguished_per_metric():
    runs = [_run((0, 0), (1, 2)), _run((None, None), (0, 0)),
            RunEvaluation("missing", "m", Path("missing/events.json"), {})]
    summary = summarize_information(runs)
    assert summary["key_entity_seen_rate"] is None
    assert summary["key_entity_trigger_rate"] == 0.5
    assert summary["coverage"]["seen"] == {
        "n": 0, "empty_runs": 1, "missing_runs": 2, "invalid_runs": 0, "excluded_runs": 3,
    }
    assert summary["coverage"]["trigger"] == {
        "n": 1, "empty_runs": 1, "missing_runs": 1, "invalid_runs": 0, "excluded_runs": 2,
    }
    empty = summarize_information([])
    assert empty["n"] == 0
    assert empty["key_entity_seen_rate"] is empty["key_entity_trigger_rate"] is None


@pytest.mark.parametrize("count,total", [
    (True, 2), (-1, 2), (3, 2), (0, -1), (0.5, 2), (0, float("inf")),
    (float("nan"), 2), ("1", 2),
])
def test_invalid_counts_are_explicitly_excluded(count, total):
    summary = summarize_information([_run((count, total), (1, 2))])
    assert summary["key_entity_seen_rate"] is None
    assert summary["coverage"]["seen"]["invalid_runs"] == 1
    assert summary["key_entity_trigger_rate"] == 0.5


def test_hits_are_deduplicated_across_lives_and_ignore_unannotated_objects():
    spec = {"map_id": "m", "seen": ["a", "b", "a"], "triggers": [
        {"targetname": "button", "output": "OnPressed"},
        {"targetname": "button", "output": "OnPressed"},
        {"targetname": "button", "output": "OnReleased"},
    ]}
    event = {"event_type": "trigger", "trigger_entity": "button",
             "trigger_function": "OnPressed"}
    payload = {"schema_version": 4,
               "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 300},
               "lives": [{"life_id": 0, "seen": ["a"], "events": [event]},
                         {"life_id": 1, "seen": ["a", "b", "other"], "events": [event]}]}
    run = evaluate_memory_run(session_payload=payload, map_spec=spec, metrics=("information",))
    summary = summarize_evaluations([run])
    assert summary["information"]["key_entity_seen_count"] == 2
    assert summary["information"]["key_entity_total"] == 2
    assert summary["information"]["key_entity_trigger_count"] == 1
    assert summary["information"]["key_entity_trigger_rate"] == 0.5


def test_suite_persists_coverage_summary_and_per_run_counts(tmp_path, monkeypatch):
    from pbench.experiments import results

    suite = tmp_path / "suite"
    suite.mkdir()
    run_dir = tmp_path / "native-m"
    run_dir.mkdir()
    spec = {"map_id": "m", "progress": [{"index": 1}], "seen": ["a", "b"],
            "triggers": [{"targetname": "button", "output": "OnPressed"}]}
    monkeypatch.setattr("pbench.eval.session_loader.load_yaml_map_spec", lambda map_id: spec)
    payload = {"schema_version": 4,
               "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 300},
               "lives": [{"life_id": 0, "seen": ["a"], "events": [
                   {"event_type": "trigger", "trigger_entity": "button",
                    "trigger_function": "OnPressed", "game_time": 10}]}]}
    (run_dir / "events.json").write_text(json.dumps(payload), encoding="utf-8")
    from dataclasses import asdict
    from pbench.eval.evaluate_multiple import evaluate_multiple_runs
    evaluated = evaluate_multiple_runs([run_dir], expected_map_runs=1)
    saved = {"runs": [results._flatten_run(asdict(run), None) for run in evaluated["runs"]],
             "summary": evaluated["summary"]}
    row = saved["runs"][0]
    for key, expected in {
        "key_entity_seen_rate": 0.5, "key_entity_seen_count": 1, "key_entity_total": 2,
        "key_entity_trigger_rate": 1, "key_entity_trigger_count": 1, "key_trigger_total": 1,
    }.items():
        assert row[key] == expected
        assert saved["summary"]["information"][key] == expected
