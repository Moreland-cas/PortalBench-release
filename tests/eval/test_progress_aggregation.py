"""Scientific scoring regressions: unequal maps, deaths, repeats and timing."""

from pathlib import Path

import pytest

from pbench.eval.aggregates.progress import summarize_progress
from pbench.eval.evaluate_one import evaluate_memory_run
from pbench.eval.types import RunEvaluation


def _run(total, prefixes, *, run_id="r"):
    """prefixes are (game time, best completed prefix) observations."""
    final = max((p for _, p in prefixes), default=0)
    return RunEvaluation(
        run_id=run_id, map_id=run_id, session_path=Path("missing/events.json"),
        records={"progress": {
            "metrics": {"max_prefix": final, "max_normalized": final / total},
            "metadata": {"total": total},
            "series": {"time_curve": [
                {"t": t, "prefix": p, "normalized": p / total}
                for t, p in prefixes
            ]},
        }},
    )


def test_unequal_map_lengths_weight_milestones_and_use_same_curve_denominator():
    summary = summarize_progress(
        [_run(3, [(10, 1)]), _run(7, [(20, 1)])],
        budgets=(10, 20, 30), curve_step_seconds=10,
    )
    assert summary["aggregation"] == "milestone_weighted_v1"
    assert summary["completed_milestones"] == 2
    assert summary["total_milestones"] == 10
    assert summary["final_progress"] == pytest.approx(0.2)
    assert "macro_final_progress" not in summary
    assert summary["progress@10s"] == pytest.approx(0.1)
    assert summary["progress@20s"] == pytest.approx(0.2)
    assert summary["curve"]["mean"] == pytest.approx([0, 0.1, 0.2, 0.2])


def test_zero_progress_and_independent_repeats_are_not_excluded_or_selected():
    summary = summarize_progress(
        [_run(3, [(10, 3)]), _run(3, [])], budgets=(30,),
    )
    assert summary["n"] == 2
    assert summary["final_progress"] == 0.5
    assert summary["total_milestones"] == 6
    assert summary["curve"]["mean"][-1] == 0.5


def test_missing_or_unscorable_record_is_visible_and_empty_scores_are_none():
    missing = RunEvaluation("missing", "missing", Path("missing"), {})
    summary = summarize_progress([missing], budgets=(30,))
    assert summary["excluded_runs"] == 1
    assert summary["n"] == 0
    assert summary["final_progress"] is None
    assert summary["curve"]["mean"] == [None] * 4


def _evaluate_lives(lives):
    return evaluate_memory_run(
        session_payload={
            "schema_version": 4,
            "run": {"run_id": "r", "map_id": "1/2", "time_limit_seconds": 30},
            "lives": [
                {"life_id": life_id, "events": [
                    {"event_type": "progress", "progress_id": str(rank), "game_time": t}
                    for t, rank in events
                ]}
                for life_id, events in enumerate(lives)
            ],
        },
        map_spec={"map_id": "1/2", "progress": [{"index": i} for i in (1, 2, 3)]},
        metrics=("progress",),
    )


def test_later_checkpoint_credits_its_prefix_across_life_restarts():
    run = _evaluate_lives([[(1, 1)], [(10, 2), (12, 3)]])
    assert run.records["progress"]["metrics"]["max_prefix"] == 3
    assert [p["prefix"] for p in run.records["progress"]["series"]["time_curve"]] == [1, 2, 3]


def test_skipped_checkpoints_are_credited_at_later_arrival_not_before():
    run = _evaluate_lives([[(2, 1), (10, 3), (12, 2)]])
    summary = summarize_progress([run], budgets=(5, 10, 15))
    assert summary["progress@5s"] == pytest.approx(1 / 3)
    assert summary["progress@10s"] == 1
    assert summary["progress@15s"] == 1
    assert run.records["progress"]["metadata"]["semantics"] == "puzzle_checkpoint_prefix_v2"


def test_final_checkpoint_alone_credits_the_whole_map():
    run = _evaluate_lives([[(10, 3)]])
    assert run.records["progress"]["metrics"]["max_normalized"] == 1


def test_death_does_not_lower_best_progress_or_double_count_replayed_nodes():
    run = _evaluate_lives([[(1, 1), (2, 2)], [(10, 1), (11, 2), (12, 3)]])
    curve = run.records["progress"]["series"]["time_curve"]
    assert [p["prefix"] for p in curve] == [1, 2, 2, 2, 3]
    summary = summarize_progress([run], budgets=(30,))
    assert summary["total_milestones"] == 3
    assert summary["final_progress"] == 1


def test_untimed_progress_counts_in_final_without_inventing_curve_time():
    run = _evaluate_lives([[(None, 1)]])
    assert run.records["progress"]["diagnostics"]["untimed_progress_event_count"] == 1
    summary = summarize_progress([run], budgets=(30,))
    assert summary["final_progress"] == pytest.approx(1 / 3)
    assert summary["progress@30s"] == 0


def test_entrance_is_admission_only_and_raw_puzzle_ids_are_preserved():
    from pbench.eval.events import progress_id_to_rank
    spec = {"map_id": "1/2", "progress": [
        {"index": 1, "predicates": ["@entrance_door", "HasPlayerPassed"]},
        {"index": 2, "predicates": ["@button", "HasBeenPressed"]},
        {"index": 3, "predicates": ["@exit_door", "HasPlayerPassed"]},
    ]}
    assert progress_id_to_rank(spec) == {"2": 1, "3": 2}
    payload = {"schema_version": 4, "run": {"run_id": "r", "map_id": "1/2", "time_limit_seconds": 30},
               "lives": [{"life_id": 1, "events": [
                   {"event_type": "progress", "progress_id": "1", "game_time": 1},
                   {"event_type": "progress", "progress_id": "2", "game_time": 10}]}]}
    run = evaluate_memory_run(session_payload=payload, map_spec=spec)
    record = run.records["progress"]
    assert record["metrics"]["max_normalized"] == 0.5
    assert record["series"]["time_curve"] == [{"t": 10.0, "prefix": 1.0, "normalized": 0.5}]
    assert record["diagnostics"]["unknown_progress_id_count"] == 0
    assert run.records["effort"]["diagnostics"]["effort_unknown_progress_id_count"] == 0
    assert run.records["penalty"]["diagnostics"]["penalty_unknown_progress_id_count"] == 0
    payload["lives"][0]["events"] = payload["lives"][0]["events"][:1]
    admission = evaluate_memory_run(session_payload=payload, map_spec=spec)
    assert admission.records["progress"]["metrics"]["max_prefix"] == 0
    assert not admission.records["task"]["metrics"]["success"]


def test_exclusion_is_specific_and_preserves_unknown_id_diagnostics():
    from pbench.maps.core.progress import is_entrance_pass
    assert is_entrance_pass({"predicate": "(entrance_door, HasPlayerPassed)"})
    assert not is_entrance_pass({"predicates": ["@entrance_door", "IsOpen"]})
    assert not is_entrance_pass({"predicates": {"and": [["@entrance_door", "HasPlayerPassed"], ["@button", "IsPressed"]]}})
    run = _evaluate_lives([[(1, "unknown")]])
    assert run.records["progress"]["diagnostics"]["unknown_progress_id_count"] == 1


def test_terminal_transport_count_stays_raw_while_scoring_count_excludes_admission():
    spec = {"map_id": "1/2", "progress": [
        {"index": 1, "predicates": ["@entrance_door", "HasPlayerPassed"]},
        {"index": 2, "predicates": ["@button", "HasBeenPressed"]},
        {"index": 3, "predicates": ["@exit_door", "HasPlayerPassed"]}]}
    payload = {"schema_version": 4, "run": {"run_id": "r", "map_id": "1/2", "time_limit_seconds": 30,
                                             "termination_protocol": 1},
        "lives": [{"life_id": 1, "events": [
            {"event_type": "progress", "progress_id": str(i), "game_time": t}
            for i, t in [(1, 1), (2, 5), (3, 10)]] + [
            {"event_type": "task_terminal", "protocol": 1, "map_id": "1/2", "reason": "progress",
             "game_time": 10, "progress_total": 3, "progress_ids": ["1", "2", "3"]}]}]}
    result = evaluate_memory_run(session_payload=payload, map_spec=spec)
    assert result.records["task"]["metrics"]["success"]
    assert result.records["progress"]["metadata"]["total"] == 2
    assert result.records["progress"]["metrics"]["max_prefix"] == 2
    assert "diagnostics" not in result.records["run"]
