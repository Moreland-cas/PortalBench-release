"""Cost accounting follows scored attempts, not wins or request success."""
import json

import pytest

from pbench.experiments.batch import scan_batch
from pbench.experiments.results import evaluate_batch
from pbench.eval.report import suite_report_payload
from tests.support.batch import make_batch, make_attempt


def _charge(attempt, amount, *, failed_request=False, finished=True):
    path = attempt / 'decisions.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    end = records.pop()
    records.append({'type': 'model_response', 'run_id': end['run_id'], 'usage': {
        'prompt_tokens': 10, 'completion_tokens': 2, 'cost': amount}})
    if failed_request:
        records.append({'type': 'model_error', 'run_id': end['run_id'], 'response_complete': False,
                        'error_category': 'transport_connection'})
    if finished:
        records.append({**end, 'model_call_count': 1})
    else:
        record = json.loads((attempt / 'record.json').read_text())
        record['state'] = 'running'
        (attempt / 'record.json').write_text(json.dumps(record))
    path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')


def test_scored_budget_failure_and_discarded_retry_are_separate(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    fault, _ = make_attempt(directory, meta, 0, stop='agent_error')
    _charge(fault, 0.4)
    scored, _ = make_attempt(directory, meta, 0, number=2, stop='time_limit')
    _charge(scored, 1.2, failed_request=True)
    state = scan_batch(directory)
    costs = state['cost_breakdown']
    assert state['counts']['valid'] == 1
    assert costs['benchmark']['reported_cost_usd'] == pytest.approx(1.2)
    assert costs['benchmark']['failed_attempts_with_unknown_usage'] == 1
    assert costs['benchmark']['cost_usd_total'] is None
    assert costs['retry_overhead']['reported_cost_usd'] == pytest.approx(0.4)
    assert costs['retry_overhead']['attempts'] == 1
    assert costs['pending']['attempts'] == 0
    assert costs['actual_spend']['reported_cost_usd'] == pytest.approx(1.6)
    assert costs['actual_spend']['cost_usd_total'] is None
    # The persisted evaluator and portable report expose the same accounting.
    result = evaluate_batch(directory, allow_partial=True)
    assert result['summary']['costs'] == costs
    report = suite_report_payload(result, [])
    assert report['costs']['metrics'] == costs
    assert 'budget-exhausted failures' in report['_report']['notes'][-1]


def test_live_attempt_is_pending_until_it_finishes_or_is_replaced(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    live, _ = make_attempt(directory, meta, 0)
    _charge(live, 0.3, finished=False)
    costs = scan_batch(directory)['cost_breakdown']
    assert costs['benchmark']['reported_cost_usd'] == 0
    assert costs['retry_overhead']['reported_cost_usd'] == 0
    assert costs['pending']['reported_cost_usd'] == pytest.approx(0.3)
    assert costs['actual_spend']['cost_usd_total'] is None
    # Replaced interrupted work becomes overhead without double counting.
    replacement, _ = make_attempt(directory, meta, 0, number=2)
    _charge(replacement, 0)
    costs = scan_batch(directory)['cost_breakdown']
    assert costs['pending']['attempts'] == 0
    assert costs['retry_overhead']['reported_cost_usd'] == pytest.approx(0.3)
    assert costs['benchmark']['cost_usd_total'] == 0
    assert costs['actual_spend']['reported_cost_usd'] == pytest.approx(0.3)


def test_discarded_valid_duplicate_is_not_added_to_benchmark_cost(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    first, _ = make_attempt(directory, meta, 0)
    _charge(first, 1)
    duplicate, _ = make_attempt(directory, meta, 0, number=2)
    _charge(duplicate, 2)
    costs = scan_batch(directory)['cost_breakdown']
    assert costs['benchmark']['cost_usd_total'] == 1
    assert costs['retry_overhead']['cost_usd_total'] == 2
    assert costs['actual_spend']['cost_usd_total'] == 3


def test_missing_selected_raw_data_does_not_claim_zero_spend(tmp_path):
    directory, meta = make_batch(tmp_path, 1)
    attempt, _ = make_attempt(directory, meta, 0)
    _charge(attempt, 1)
    scan_batch(directory)
    attempt.rename(attempt.with_name('removed-attempt'))
    costs = scan_batch(directory)['cost_breakdown']
    assert costs['benchmark']['missing_logs'] == 1
    assert costs['benchmark']['cost_usd_total'] is None
    assert costs['actual_spend']['cost_usd_total'] is None
