"""Scientific reporting regressions: scope, unknown charges and diagnostic separation."""
from copy import deepcopy

import pytest

from pbench.eval.report_charts import behavior_map_charts, family_charts, map_charts, resource_charts, run_behavior_charts
from pbench.eval.report_schema import apply_report_schema, read_timing_snapshot, timing_metrics


def test_report_classifies_transport_separately_and_keeps_known_spend_visible():
    payload = {"_report": {"kind": "suite"},
               "friction": {"metrics": {"transport_failed_decisions": 8, "envelope_validity_rate": .9}},
               "usage": {"metrics": {"cost_usd_total": None, "reported_cost_usd": 2}},
               "attempt_usage": {"metrics": {
                   "selected": {"reported_cost_usd": 2, "cost_usd_total": None,
                                "failed_attempts_with_unknown_usage": 8},
                   "nonselected": {"reported_cost_usd": .5, "cost_usd_total": .5}}}}
    original = deepcopy(payload)
    result = apply_report_schema(payload, rows=[{"wall_s": 100}, {"wall_s": 200}])
    assert payload == original
    assert result["_report"]["overview"]["reported_cost_usd"] == 2.5
    assert result["_report"]["overview"]["exact_cost_usd"] is None
    assert result["_report"]["overview"]["selected_map_wall_seconds"] == 300
    assert result["_report"]["overview"]["batch_wall_seconds"] is None
    assert result["friction"]["category"] == "behavior"
    assert "transport_failed_decisions" not in result["friction"]["metrics"]
    assert result["service_health"]["category"] == "diagnostics"
    assert result["service_health"]["metrics"]["transport_failed_decisions"] == 8


def test_current_cost_breakdown_takes_precedence_over_selected_usage():
    result = apply_report_schema({"usage": {"metrics": {"reported_cost_usd": 1}},
        "costs": {"metrics": {"actual_spend": {"reported_cost_usd": 7, "cost_usd_total": None}}}})
    assert result["_report"]["overview"]["reported_cost_usd"] == 7
    assert result["_report"]["overview"]["cost_incomplete"]


def test_parallel_wall_times_are_not_used_to_infer_batch_duration():
    rows = [{"wall_s": 100}, {"wall_s": 200}]
    assert timing_metrics({"total_wall_seconds": 12}, rows)["batch_execution_wall_seconds"] is None
    old = {"total_wall_seconds": 12, "invocations": [{"total_wall_seconds": 20}, {"total_wall_seconds": 12}]}
    assert timing_metrics(old, rows)["batch_execution_wall_seconds"] == 32
    old["cumulative_execution_wall_seconds"] = None  # Explicitly unknown must remain unknown.
    assert timing_metrics(old, rows)["batch_execution_wall_seconds"] is None
    assert timing_metrics({}, [{"wall_s": None}])["selected_map_wall_seconds"] is None


def timeline_summary():
    return {"progress": {"curve": {"times": [0, 5, 10, 20], "mean": [0, .25, .5, .5], "complete": True}},
            "usage": {"token_timeline": {"n": 1, "budget_seconds": 20, "coverage": {}, "events": [
                {"t": 0, "reported_input_tokens": 100, "reported_output_tokens": 20,
                 "reported_cost_usd": .1, "unknown_cost_attempts": 0},
                {"t": 10, "reported_input_tokens": 50, "reported_output_tokens": 0,
                 "reported_cost_usd": 0, "unknown_cost_attempts": 1}]}}}


def test_resource_xy_preserves_progress_jumps_during_resource_plateaus():
    summary = timeline_summary()
    charts = resource_charts(summary)
    token = next(c for c in charts if c["options"]["xKey"] == "reported_tokens")
    assert [(r["t"], r["reported_tokens"], r["progress"]) for r in token["rows"]] == [
        (0, 120, 0), (5, 120, .25), (10, 170, .5), (20, 170, .5)]
    cost = next(c for c in charts if c["options"]["xKey"] == "reported_cost_usd")
    assert cost["rows"][-1]["reported_cost_usd"] == pytest.approx(.1)
    assert "Unknown usage" in cost["note"]


def test_old_snapshot_without_cost_events_does_not_invent_a_cost_curve():
    summary = timeline_summary()
    for event in summary["usage"]["token_timeline"]["events"]:
        del event["reported_cost_usd"]
    assert all(c["options"]["xKey"] != "reported_cost_usd" for c in resource_charts(summary))
    summary["usage"]["token_timeline"]["coverage"]["untimed_responses"] = 1
    assert resource_charts(summary) == []


def test_independent_map_results_use_scatter_and_missing_tokens_stay_unknown():
    charts = map_charts([{"map": "a", "progress_max": .5, "wall_s": 10,
                         "prompt_tokens": None, "completion_tokens": 2,
                         "reported_cost_usd": .1}])
    assert len(charts) == 2
    assert all(chart["kind"] == "scatter" for chart in charts)
    assert all(chart["rows"][0]["tokens"] is None for chart in charts)


def test_environment_endings_are_diagnostics_not_task_outcomes():
    result = apply_report_schema({"outcome": {"metrics": {
        "status_counts": {"completed": 3, "environment_error": 1},
        "status_rate": {"completed": .75, "environment_error": .25}}}})
    assert result["outcome"]["metrics"]["status_counts"] == {"completed": 3}
    assert result["service_health"]["metrics"]["infrastructure_status_counts"] == {"environment_error": 1}


def test_optional_timing_corruption_does_not_block_scores(tmp_path):
    path = tmp_path / "timing.json"
    path.write_text("{broken", encoding="utf-8")
    assert "timing_error" in read_timing_snapshot(path, "batch")
    path.write_text('{"suite": "other-batch", "cumulative_execution_wall_seconds": 42}', encoding="utf-8")
    timing = read_timing_snapshot(path, "batch")
    result = apply_report_schema({"_report": {"kind": "suite"}}, timing=timing)
    assert result["_report"]["overview"]["batch_wall_seconds"] is None
    assert "timing_error" in result["service_health"]["metrics"]


def test_cost_timeline_comes_from_audited_response_and_failed_attempt(tmp_path):
    import json
    from pbench.eval.runlog import load_run_log
    from pbench.eval.aggregates.tokens import summarize_token_timeline
    frame = {"life_id": 0, "env_step": 0}
    records = [{"type": "run_start", "map_id": "map"},
               {"type": "observation", "frame_ref": frame, "game_time_seconds": 3},
               {"type": "model_response", "frame_ref": frame, "agent_step": 1,
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": .03}},
               {"type": "model_error", "frame_ref": frame, "agent_step": 2,
                "diagnostics": {"usage": {"cost": .01}}},
               {"type": "run_end", "status": "time_limit", "model_call_count": 1}]
    (tmp_path / "decisions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
    log = load_run_log(tmp_path)
    timeline = summarize_token_timeline([log], budget_seconds=300)
    assert timeline["events"][0]["reported_cost_usd"] == pytest.approx(.04)
    assert log.usage.cost_usd is None  # Reported failure subtotal does not establish a complete bill.
    assert log.usage.reported_cost_usd == pytest.approx(.04)


def test_behavior_charts_preserve_conditional_counts_and_real_zeros():
    summary = {"effort": {"run_path_to_progress": {
        "2": {"mean": None, "count": 0, "reached_count": 1, "reached_rate": .5, "value_rate": 0},
        "1": {"mean": 300, "count": 2, "reached_count": 2, "reached_rate": 1, "value_rate": 1}},
        "totals": {"path": {"mean": None, "count": 0, "missing_runs": 2}}},
        "penalty": {"totals": {"death_count": {"mean": 0, "count": 2},
                               "portal_spawned_count": {"mean": 4, "count": 2}}}}
    original = deepcopy(summary)
    charts = family_charts(summary)
    assert summary == original
    path = next(chart for chart in charts["effort"] if chart["id"] == "effort_run_path")
    assert [point["rank"] for point in path["rows"]] == [1, 2]
    assert path["rows"][1]["mean"] is None
    assert path["rows"][1]["reached_rate"] == .5
    events = charts["penalty"][0]["rows"]
    assert [point["count"] for point in events] == [0, 4, None]


def test_memory_charts_keep_empty_bins_and_do_not_infer_usage_from_budget_max():
    evolution = [{"progress": .1, "mean_text_chars": 300, "mean_image_count": 2, "n": 3},
                 {"progress": .2, "mean_text_chars": None, "mean_image_count": None, "n": 0}]
    memory = {"n": 2, "n_enabled": 1, "evolution": evolution, "budget_chars": 4096,
              "budget_utilization_chars": None, "budget_utilization_images": .4,
              "updates_per_run": {"mean": 3}, "truncated_updates_total": 0,
              "dropped_images_total": 0, "churn_chars_per_update": 45}
    charts = {chart["id"]: chart for chart in family_charts({"memory": memory})["memory"]}
    assert charts["memory_mean_text_chars"]["rows"] == evolution
    assert charts["memory_mean_image_count"]["rows"][1]["mean_image_count"] is None
    assert "weighted by updates" in charts["memory_mean_text_chars"]["note"]
    assert charts["memory_mean_text_chars"]["options"]["xKey"] == "progress"
    assert charts["memory_utilization"]["rows"][0]["fraction"] is None
    assert charts["memory_utilization"]["rows"][1]["fraction"] == .4
    assert charts["memory_pressure"]["collapsed"] and charts["memory_churn"]["collapsed"]


def test_run_and_map_behavior_charts_use_recorded_coordinates_only():
    report = {"effort": {"metrics": {"run_path_to_progress": {"1": 30}, "path_total": 80},
                          "series": {"life_totals": [{"life_id": 0, "path": 80, "view": None}]}},
              "penalty": {"metrics": {"death_count": 0, "portal_spawned@p1": 3}},
              "information": {"metrics": {"key_entity_seen_rate": 1, "key_entity_seen_count": 2},
                              "metadata": {"key_entity_total": 2}}}
    charts = run_behavior_charts(report)
    assert charts["effort"][0]["rows"] == [{"rank": 1, "mean": 30}]
    assert charts["information"][0]["rows"][0]["total"] == 2
    assert next(chart for chart in charts["penalty"] if chart["id"] == "penalty_portal_spawned")["rows"] == [{"rank": 1, "mean": 3}]
    points = behavior_map_charts([{"map": "a", "progress_max": .5, "key_entity_seen_rate": 1,
                                  "effort": report["effort"]},
                                 {"map": "b", "progress_max": .8, "effort": {"metrics": {"path_total": None}}}])
    assert len(points["information"]) == 1 and len(points["effort"]) == 1
    assert points["effort"][0]["kind"] == "scatter"
    assert points["effort"][0]["rows"][1]["path"] is None
