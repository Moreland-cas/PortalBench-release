"""Cost and cache-write accounting must distinguish missing data from zero."""
import json

import pytest

from pbench.eval.aggregates.usage import summarize_usage
from pbench.eval.runlog import load_run_log


def _log(path, usages, *, extra=(), finished=True):
    path.mkdir(parents=True, exist_ok=True)
    records = [{"type": "run_start", "map_id": "test"}]
    for index, usage in enumerate(usages, start=1):
        records.append({"type": "model_response", "agent_step": index, "usage": usage})
    records.extend(extra)
    if finished:
        records.append({"type": "run_end", "status": "time_limit",
                        "model_call_count": len(usages)})
    (path / "decisions.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    return load_run_log(path)


def _usage(cost=0.002, writes=64):
    return {"prompt_tokens": 100, "completion_tokens": 20, "cost": cost,
            "prompt_tokens_details": {"cache_write_tokens": writes},
            "cost_details": {"upstream_inference_cost": cost,
                             "upstream_inference_prompt_cost": cost / 4,
                             "upstream_inference_completions_cost": cost * 3 / 4}}


def test_cost_and_cache_write_totals_and_distributions(tmp_path):
    a = _log(tmp_path / "a", [_usage(), _usage(0.003, 32)])
    b = _log(tmp_path / "b", [_usage(0.001, 0)])
    assert a.usage.cost_usd == pytest.approx(0.005)
    assert a.usage.cache_write_tokens == 96
    result = summarize_usage([a, b])
    assert result["cost_usd_total"] == pytest.approx(0.006)
    assert result["reported_cost_usd"] == pytest.approx(0.006)
    assert result["cost_usd_per_run"]["mean"] == pytest.approx(0.003)
    assert result["cache_write_tokens_total"] == 96
    assert result["cache_write_tokens_per_run"]["mean"] == 48
    assert result["cost_usage"]["reported_fraction"] == 1
    assert result["cache_write_usage"]["reported_calls"] == 3
    details = result["cost_details"]
    assert details["upstream_inference_cost"]["total_usd"] == pytest.approx(0.006)
    assert details["upstream_inference_prompt_cost"]["total_usd"] == pytest.approx(0.0015)
    # The total remains usage.cost; the overlapping breakdown is never added again.
    assert result["cost_usd_total"] == result["cost_details"]["upstream_inference_cost"]["total_usd"]


def test_partial_cost_and_cache_write_have_reported_subtotals_only(tmp_path):
    missing = {"prompt_tokens": 100, "completion_tokens": 20}
    log = _log(tmp_path, [_usage(), missing])
    result = summarize_usage([log])
    assert log.usage.cost_usd is None
    assert log.usage.cache_write_tokens is None
    assert result["cost_usd_total"] is None
    assert result["reported_cost_usd"] == pytest.approx(0.002)
    assert result["cache_write_tokens_total"] is None
    assert result["reported_cache_write_tokens"] == 64
    assert result["cost_usage"]["missing_calls"] == 1
    assert result["cache_write_usage"]["reported_fraction"] == 0.5
    assert result["cost_details"]["upstream_inference_cost"]["total_usd"] is None
    assert result["cost_details"]["upstream_inference_cost"]["reported_usd"] == pytest.approx(0.002)


def test_zero_cost_and_zero_cache_writes_are_reported_values(tmp_path):
    result = summarize_usage([_log(tmp_path, [_usage(0, 0)])])
    assert result["cost_usd_total"] == 0
    assert result["cache_write_tokens_total"] == 0
    assert result["cost_usage"]["reported_fraction"] == 1


@pytest.mark.parametrize("value", [None, True, -1, float("nan"), float("inf"), "0.01"])
def test_invalid_cost_values_do_not_become_zero(tmp_path, value):
    usage = _usage()
    usage["cost"] = value
    result = summarize_usage([_log(tmp_path, [usage])])
    assert result["cost_usd_total"] is None
    assert result["cost_usage"]["missing_calls"] == 1


@pytest.mark.parametrize("finished,extra", [
    (False, []),
    (True, [{"type": "model_error", "response_complete": False}]),
])
def test_interruption_or_failed_attempt_makes_total_unknown(tmp_path, finished, extra):
    result = summarize_usage([_log(tmp_path, [_usage()], extra=extra, finished=finished)])
    assert result["cost_usd_total"] is None
    assert result["cache_write_tokens_total"] is None
    assert result["reported_cost_usd"] == pytest.approx(0.002)
    assert result["cost_usage"]["reported_fraction"] == 1
    assert result["cost_details"]["upstream_inference_cost"]["total_usd"] is None


def test_invalid_complete_output_does_not_double_count_cost(tmp_path):
    log = _log(tmp_path, [_usage()], extra=[
        {"type": "model_error", "response_complete": True, "api_seconds": 0}])
    result = summarize_usage([log])
    assert result["cost_usd_total"] == pytest.approx(0.002)
    assert result["cost_usage"]["failed_attempts_with_unknown_usage"] == 0


def test_midstream_failure_retains_reported_subtotals_without_counting_completed_return(tmp_path):
    log = _log(tmp_path, [_usage()], extra=[{
        'type': 'model_error', 'response_complete': False, 'error_category': 'provider_refusal',
        'diagnostics': {'usage': {'cost': 0.003, 'prompt_tokens': 40, 'completion_tokens': 5}},
    }])
    result = summarize_usage([log])
    assert log.usage.calls == 1
    assert result['cost_usage']['reported_calls'] == 1
    assert result['cost_usage']['failed_attempts_with_unknown_usage'] == 1
    assert result['reported_cost_usd'] == pytest.approx(0.005)
    assert result['reported_failed_cost_usd'] == pytest.approx(0.003)
    assert result['reported_input_tokens'] == 140
    assert result['reported_output_tokens'] == 25
    assert result['cost_usd_total'] is None


def test_cost_breakdown_coverage_is_per_component(tmp_path):
    second = _usage()
    second["cost_details"].pop("upstream_inference_prompt_cost")
    result = summarize_usage([_log(tmp_path, [_usage(), second])])
    assert result["cost_usd_total"] == pytest.approx(0.004)
    partial = result["cost_details"]["upstream_inference_prompt_cost"]
    assert partial["total_usd"] is None
    assert partial["reported_calls"] == 1
    assert partial["reported_fraction"] == 0.5
    assert result["cost_details"]["upstream_inference_cost"]["total_usd"] == pytest.approx(0.004)


def test_partial_cache_and_reasoning_details_are_not_exact_totals(tmp_path):
    details = {'prompt_tokens': 100, 'completion_tokens': 20,
               'prompt_tokens_details': {'cached_tokens': 50},
               'completion_tokens_details': {'reasoning_tokens': 10}}
    missing = {'prompt_tokens': 100, 'completion_tokens': 20}
    a = _log(tmp_path / 'partial', [details, missing])
    b = _log(tmp_path / 'known', [details])
    summary = summarize_usage([a, b])
    assert a.usage.cached_tokens is a.usage.reasoning_tokens is None
    assert summary['cached_fraction'] is summary['reasoning_fraction'] is None
    assert summary['reported_cached_tokens'] == 100
    assert summary['reported_reasoning_tokens'] == 20
    assert summary['cached_usage']['reported_calls'] == 2
    assert summary['cached_usage']['missing_calls'] == 1
    assert summary['reasoning_usage']['reported_fraction'] == pytest.approx(2 / 3)


def test_complete_and_explicit_zero_detail_usage_produce_exact_ratios(tmp_path):
    usages = [{'prompt_tokens': 100, 'completion_tokens': 20,
               'prompt_tokens_details': {'cached_tokens': cached},
               'completion_tokens_details': {'reasoning_tokens': reasoning}}
              for cached, reasoning in [(50, 10), (0, 0)]]
    summary = summarize_usage([_log(tmp_path, usages)])
    assert summary['cached_fraction'] == .25
    assert summary['reasoning_fraction'] == .25
    assert summary['cached_usage']['reported_fraction'] == 1
    assert summary['reasoning_usage']['reported_fraction'] == 1


def test_finished_run_without_requests_has_zero_resource_totals(tmp_path):
    log = _log(tmp_path, [])
    assert log.usage.cost_usd == log.usage.cache_write_tokens == 0
    assert log.usage.cached_tokens == log.usage.reasoning_tokens == 0
    assert summarize_usage([log])['cost_usd_total'] == 0


def test_empty_summary_does_not_invent_zero_cost():
    result = summarize_usage([])
    assert result["cost_usd_total"] is None
    assert result["cache_write_tokens_total"] is None
    assert result["cost_usage"]["reported_fraction"] is None
