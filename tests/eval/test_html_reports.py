"""Offline report exports preserve metric semantics and need no external assets."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote

import pytest

from pbench.eval.evaluate_one import evaluate_run, main
from pbench.eval.report import run_report_payload, write_run_report
from pbench.eval.html_report import build_eval_html
from pbench.experiments import results


@pytest.fixture(autouse=True)
def repository_map(monkeypatch):
    monkeypatch.setattr("pbench.eval.session_loader.load_yaml_map_spec", lambda map_id:
                        {"map_id": map_id, "progress": [{"index": i} for i in range(1, 4)]})


def test_report_keeps_template_tokens_in_user_content_literal():
    value = "@@PBENCH_SCRIPT@@ </script> @@PBENCH_PAYLOAD@@"
    html = build_eval_html({"run_id": value})
    embedded = re.search(
        r'<script id="payload" type="application/json">(.*?)</script>', html, re.S,
    )[1]
    assert json.loads(embedded)["run_id"] == value
    assert "<style>@@PBENCH_STYLE@@" not in html
    assert "<script>@@PBENCH_SCRIPT@@" not in html


def _fixture_run(root: Path, *, unknown_usage=False, run_end=True) -> Path:
    run_dir = root / "native-map with #spaces-20261021-abc"
    run_dir.mkdir(parents=True)
    spec = {"map_id": "map", "progress": [{"index": i} for i in range(1, 4)]}
    session = {"schema_version": 4,
               "run": {"run_id": "run", "map_id": "map", "time_limit_seconds": 300},
               "lives": [{"life_id": 0, "events": [
                   {"event_type": "progress", "progress_id": "1", "game_time": 10.3,
                    "completed_model_calls": 1}]}]}
    (run_dir / "events.json").write_text(json.dumps(session), encoding="utf-8")
    records = [{"type": "run_start", "map_id": "map", "time_limit_seconds": 300,
                "max_model_calls": 300, "max_decisions": 500},
               {"type": "observation", "frame_ref": {"life_id": 0, "env_step": 0},
                "game_time_seconds": 0},
               {"type": "model_request", "prompt": "do not embed raw prompts"},
               {"type": "model_response", "agent_step": 1,
                "frame_ref": {"life_id": 0, "env_step": 0},
                "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                          "reasoning_tokens": 10, "cost": 0.01}},
               {"type": "observation", "frame_ref": {"life_id": 0, "env_step": 1},
                "game_time_seconds": 11},
               {"type": "model_response", "agent_step": 2,
                "frame_ref": {"life_id": 0, "env_step": 1},
                "usage": None if unknown_usage else {"prompt_tokens": 30, "completion_tokens": 5, "cost": 0.02}}]
    if run_end:
        records.append({"type": "run_end", "status": "model_call_limit", "stop_reason": "model_call_limit",
                        "model_call_count": 2, "agent_step": 2, "game_time_seconds": 12})
    (run_dir / "decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return run_dir


def _embedded(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)[1])


def test_run_report_keeps_exact_times_budget_and_token_semantics(tmp_path):
    run_dir = _fixture_run(tmp_path)
    result = evaluate_run(run_dir / "events.json")
    report = write_run_report(result)
    saved = _embedded(report)
    assert saved["progress"]["metrics"] == result.records["progress"]["metrics"]
    assert saved["progress"]["charts"][0]["rows"] == [
        {"t": 0, "progress": 0}, {"t": 10.3, "progress": 1 / 3}, {"t": 300, "progress": 1 / 3}]
    assert saved["usage"]["metrics"]["cost_usd_total"] == pytest.approx(0.03)
    assert saved["usage"]["charts"][0]["rows"][-1] == {
        "t": 300, "input_tokens": 130, "output_tokens": 25, "total_tokens": 155}
    assert saved["budget"]["metrics"]["model_call_utilization"] == 2 / 300
    assert saved["budget"]["metrics"]["game_time_seconds"] == 12
    assert saved["integrity"]["metrics"]["complete"]
    assert "do not embed raw prompts" not in report.read_text(encoding="utf-8")
    assert "charts" not in result.records["progress"]  # Report construction stays pure.


@pytest.mark.parametrize("unknown_usage,run_end", [(True, True), (False, False)])
def test_unknown_costs_and_curves_are_never_imputed(tmp_path, unknown_usage, run_end):
    run_dir = _fixture_run(tmp_path, unknown_usage=unknown_usage, run_end=run_end)
    saved = run_report_payload(evaluate_run(run_dir / "events.json"))
    assert saved["usage"]["metrics"]["cost_usd_total"] is None
    tokens = saved["usage"]["charts"][0]["rows"]
    assert tokens[-1]["total_tokens"] is None
    if unknown_usage:
        assert tokens[0]["total_tokens"] == 120
        assert tokens[-1]["input_tokens"] is None
    if not run_end:
        assert all(row["progress"] is None for row in saved["progress"]["charts"][0]["rows"])


def test_human_report_needs_only_events_and_does_not_claim_zero_model_cost(tmp_path):
    run_dir = _fixture_run(tmp_path)
    (run_dir / "decisions.jsonl").unlink()
    payload = _embedded(write_run_report(evaluate_run(run_dir / "events.json")))
    assert payload["progress"]["metrics"]["max_normalized"] == 1 / 3
    assert payload["usage"]["metrics"]["cost_usd_total"] is None
    assert "Human sessions" in " ".join(payload["_report"]["notes"])


@pytest.mark.parametrize("planned", [1, 2])
@pytest.mark.parametrize("partial", [False, True])
def test_suite_exports_portable_reports_from_the_persisted_cohort(tmp_path, monkeypatch, planned, partial):
    run_dir = _fixture_run(tmp_path / "data")
    suite = tmp_path / "suite"
    suite.mkdir()
    from dataclasses import asdict
    from pbench.eval.evaluate_multiple import evaluate_multiple_runs
    from pbench.eval.report import write_suite_reports
    evaluated = evaluate_multiple_runs([run_dir], expected_map_runs=planned)
    result = {"id": "suite", "runs": [results._flatten_run(asdict(run), None)
              for run in evaluated["runs"]], "summary": evaluated["summary"]}
    if partial:
        result.update(partial=True, snapshot_at="2026-10-23T00:00:00+00:00",
                      coverage={"valid": 1, "planned": planned, "lifecycle": "stopped"})
    write_suite_reports(suite, evaluated["runs"], result)
    overview = _embedded(suite / ("partial-report.html" if partial else "report.html"))
    if partial:
        assert overview["_report"]["partial"] is True
        assert overview["coverage"]["metrics"]["planned"] == planned
    assert overview["integrity"]["metrics"] == result["summary"]["integrity"]
    assert overview["progress"]["charts"][0]["rows"][-1]["t"] == 300
    assert overview["progress"]["metrics"]["final_progress"] == 1 / 3
    assert overview["usage"]["metrics"]["cost_usd_total"] == result["summary"]["usage"]["cost_usd_total"]
    link = overview["runs"]["series"]["map_runs"][0]["report_href"]
    assert link.startswith("partial-reports/" if partial else "reports/")
    assert "%23" in link and "%20" in link
    report = suite / unquote(link)
    assert _embedded(report)["run_id"] == "run"
    if planned == 2:
        assert not overview["integrity"]["metrics"]["complete"]
        assert all(row["progress"] is None for row in overview["progress"]["charts"][0]["rows"])
    # Outputs are relocatable with their reports folder, without the source runs.
    assert not (run_dir / "evaluation.html").exists()


def test_single_cli_exports_default_custom_and_selected_metrics(tmp_path, capsys):
    run_dir = _fixture_run(tmp_path)
    main([str(run_dir), "--html"])
    assert _embedded(run_dir / "evaluation.html")["run_id"] == "run"
    captured = capsys.readouterr()
    assert json.loads(captured.out)["run_id"] == "run"
    assert "HTML report:" in captured.err
    path = tmp_path / "custom.html"
    main([str(run_dir), "--metrics", "effort", "--html", str(path)])
    assert _embedded(path)["effort"]["metrics"]["path_total"] is None


def test_payload_escaping_and_external_asset_independence(tmp_path):
    hostile = '</script><!--<script src="https://example.com/evil.js">'
    html = build_eval_html({"run_id": hostile, "task": {"metrics": {"label": hostile}}})
    path = tmp_path / "escaped.html"
    path.write_text(html, encoding="utf-8")
    assert _embedded(path)["run_id"] == hostile

    class Inspector(HTMLParser):
        scripts = 0
        external_assets = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "script":
                self.scripts += 1
            if tag in ("script", "link", "img", "iframe") and (attrs.get("src") or attrs.get("href")):
                self.external_assets.append(attrs)

    parser = Inspector()
    parser.feed(html)
    assert parser.scripts == 2
    assert parser.external_assets == []


def test_snapshot_refresh_preserves_scores_and_rejects_mixed_cohorts(tmp_path):
    from dataclasses import asdict
    from pbench.eval.evaluate_multiple import evaluate_multiple_runs
    from pbench.eval.refresh_report import refresh_report
    from pbench.eval.report import write_suite_reports
    directory = _fixture_run(tmp_path / "data")
    evaluated = evaluate_multiple_runs([directory], expected_map_runs=1)
    suite = tmp_path / "batch"
    suite.mkdir()
    saved = {"id": "batch", "runs": [{**results._flatten_run(asdict(run), None), "run_id": run.run_id}
                                       for run in evaluated["runs"]],
             "summary": evaluated["summary"]}
    snapshot = suite / "results.json"
    snapshot.write_text(json.dumps(saved), encoding="utf-8")
    original = snapshot.read_bytes()
    write_suite_reports(suite, evaluated["runs"], saved)
    report = refresh_report(snapshot)
    assert snapshot.read_bytes() == original
    assert _embedded(report)["_report"]["schema_version"] == 2
    assert _embedded(report)["progress"]["metrics"]["final_progress"] == saved["summary"]["progress"]["final_progress"]
    first = _embedded(report)
    assert _embedded(refresh_report(snapshot)) == first
    comparison = tmp_path / "comparison.html"
    from pbench.eval.report import write_html_report
    write_html_report(comparison, {"_report": {"kind": "comparison", "comparison": {"batches": [{"id": "batch"}]}}})
    linked = refresh_report(snapshot, comparison_report=comparison)
    assert _embedded(linked)["_report"]["comparison_href"] == "../comparison.html"
    assert _embedded(refresh_report(snapshot))["_report"]["comparison_href"] == "../comparison.html"
    assert snapshot.read_bytes() == original
    saved["runs"][0]["run_id"] = "different-run"
    snapshot.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="identity"):
        refresh_report(snapshot)
