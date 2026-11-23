"""Model efficiency excludes failed attempts, while operational time retains them."""
import json
from dataclasses import asdict

import pytest

from pbench.eval.aggregates.usage import summarize_usage
from pbench.eval.evaluate_multiple import summarize_evaluations
from pbench.eval.evaluate_one import evaluate_memory_run
from pbench.eval.html_report import build_eval_html
from pbench.eval.report import run_report_payload, suite_report_payload
from pbench.eval.runlog import load_run_log
from pbench.experiments.results import _flatten_run


def records():
    return [
        {"type": "run_start", "map_id": "m", "max_interactions": 300},
        {"type": "model_error", "agent_step": 1, "response_complete": False,
         "api_seconds": 2, "retry_delay_seconds": 3, "error_category": "transport_timeout"},
        {"type": "model_response", "agent_step": 1, "api_seconds": 5},
        {"type": "model_response", "agent_step": 2, "api_seconds": 7, "raw_text": "invalid JSON"},
        {"type": "model_error", "agent_step": 2, "response_complete": True,
         "api_seconds": 0, "error_category": "invalid_json"},
        {"type": "agent_action", "agent_step": 2, "parse_error": "invalid JSON"},
        {"type": "model_response", "agent_step": 3, "api_seconds": 3, "raw_text": ""},
        {"type": "model_error", "agent_step": 3, "response_complete": True,
         "api_seconds": 0, "error_category": "empty_output"},
        {"type": "run_end", "status": "time_limit", "agent_step": 3, "model_call_count": 3,
         "game_time_seconds": 300, "model_api_seconds": 17, "model_inference_seconds": 20},
    ]


def load(path, entries):
    path.mkdir(parents=True, exist_ok=True)
    (path / "decisions.jsonl").write_text(
        "".join(json.dumps({"run_id": "r", **e}) + "\n" for e in entries), encoding="utf-8")
    return load_run_log(path)


def evaluation(path):
    return evaluate_memory_run(
        session_payload={"schema_version": 4, "run": {"run_id": "r", "map_id": "m", "time_limit_seconds": 300},
                         "lives": [{"life_id": 0, "events": []}]},
        map_spec={"map_id": "m", "progress": [{"index": 1}]},
        session_path=path / "events.json")


def test_legacy_log_reconstructs_both_times_and_preserves_format_failures(tmp_path):
    log = load(tmp_path, records())
    assert log.model_response_seconds == 15  # 5 + invalid JSON 7 + empty output 3.
    assert log.model_request_recovery_seconds == 20  # Includes failed request 2 and backoff 3.
    assert log.model_api_seconds == 17  # Legacy value keeps its old meaning.
    summary = summarize_usage([log])
    assert summary["model_response_seconds_total"] == 15
    assert summary["model_request_recovery_seconds_total"] == 20
    assert summary["model_time_coverage"] == {
        "runs": 1, "response_timed_runs": 1, "request_recovery_timed_runs": 1,
        "response_calls": 3, "timed_response_calls": 3}
    assert summary["decision_latency_seconds"] == {"n": 3, "p50": 5, "p95": 7}


@pytest.mark.parametrize("seconds", [None, -1, float("nan"), float("inf")])
def test_missing_response_duration_keeps_total_unknown(tmp_path, seconds):
    entries = records()
    entries[2]["api_seconds"] = seconds
    log = load(tmp_path, entries)
    summary = summarize_usage([log])
    assert log.model_response_seconds is None
    assert summary["model_response_seconds_total"] is None
    assert summary["model_time_coverage"]["timed_response_calls"] == 2
    assert summary["model_request_recovery_seconds_total"] == 20


def test_incomplete_log_and_legacy_missing_envelope_remain_unknown(tmp_path):
    entries = records()
    entries[-1].pop("model_inference_seconds")
    log = load(tmp_path, entries)
    assert log.model_response_seconds == 15
    assert log.model_request_recovery_seconds is None  # API time cannot reconstruct waits.
    log = load(tmp_path, entries[:-1])
    assert log.model_response_seconds is None
    assert summarize_usage([log])["model_request_recovery_seconds_total"] is None


def test_zero_calls_are_zero_and_explicit_recovery_field_is_used(tmp_path):
    log = load(tmp_path, [records()[0], {"type": "run_end", "status": "time_limit",
        "agent_step": 0, "model_call_count": 0, "model_request_recovery_seconds": 0}])
    assert log.model_response_seconds == log.model_request_recovery_seconds == 0
    assert summarize_usage([log])["model_response_seconds_total"] == 0


@pytest.mark.parametrize('value', [True, -1, float('nan'), float('inf')])
def test_invalid_terminal_times_do_not_poison_distributions(tmp_path, value):
    entries = records()
    entries[-1].update(wall_elapsed_seconds=value, model_api_seconds=value,
                       game_time_seconds=value)
    log = load(tmp_path, entries)
    summary = summarize_usage([log])
    assert log.game_time_seconds is None
    assert summary['wall_seconds_per_run'] is None
    assert summary['api_seconds_per_run'] is None


def test_json_and_both_html_report_levels_publish_distinct_times(tmp_path):
    log = load(tmp_path, records())
    run = evaluation(tmp_path)
    flat = _flatten_run(asdict(run), log)
    assert flat["game_time_seconds"] == 300
    assert flat["model_response_seconds"] == 15
    assert flat["model_request_recovery_seconds"] == 20
    summary = summarize_evaluations([run], run_logs={tmp_path.resolve(): log})
    payloads = [run_report_payload(run, run_logs={tmp_path.resolve(): log}),
                suite_report_payload({"id": "s", "summary": summary}, [])]
    for payload in payloads:
        assert payload["usage"]["metrics"]["model_response_seconds_total"] == 15
        assert payload["usage"]["metrics"]["model_request_recovery_seconds_total"] == 20
        html = build_eval_html(payload)
        assert "Completed-response time (s)" in html
        assert "Requests + recovery incl. retries (s)" in html
        assert "do not add them" in html


def test_missing_planned_run_cannot_report_known_cohort_totals(tmp_path):
    entries = records()
    # Complete details in the collected run must not hide a missing map.
    entries = [entry for entry in entries if entry['type'] != 'model_error']
    for entry in entries:
        if entry['type'] == 'model_response':
            entry['usage'] = {'prompt_tokens': 100, 'completion_tokens': 20,
                              'prompt_tokens_details': {'cached_tokens': 50},
                              'completion_tokens_details': {'reasoning_tokens': 10}}
    log = load(tmp_path, entries)
    assert summarize_usage([log])['cached_fraction'] == .5
    assert summarize_usage([log])['reasoning_fraction'] == .5
    summary = summarize_evaluations([evaluation(tmp_path)], expected_map_runs=2,
                                   run_logs={tmp_path.resolve(): log})
    assert summary["usage"]["cohort_complete"] is False
    assert summary["usage"]["model_response_seconds_total"] is None
    assert summary["usage"]["model_request_recovery_seconds_total"] is None
    assert summary['usage']['cached_fraction'] is None
    assert summary['usage']['reasoning_fraction'] is None
