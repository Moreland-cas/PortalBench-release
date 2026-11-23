"""Suite timing across resumes must distinguish execution from operator waits."""
import json

import pytest

from pbench.experiments import scheduler
from pbench.experiments.scheduler import TimingLog


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_resume_excludes_idle_gap_from_execution_and_keeps_it_in_elapsed(tmp_path, monkeypatch):
    epoch = [1_700_000_000.0]
    monkeypatch.setattr(scheduler.time, "time", lambda: epoch[0])
    path = tmp_path / "timing.json"
    log = TimingLog.create(path, suite="s", arm="parallel", workers=16)
    log.payload["invocations"] = [{"id": "first"}]
    epoch[0] += 60
    log.finish(60, complete=False)
    first = read(path)["invocations"][0].copy()

    epoch[0] += 3600  # Wait an hour before resuming.
    log = TimingLog.resume(path, suite="s", arm="parallel", workers=4)
    assert read(path)["current_invocation_wall_seconds"] == 0
    assert read(path)["cumulative_execution_wall_seconds"] == 60
    assert read(path)["invocations"][0] == first
    log.payload["invocations"].append({"id": "second"})
    epoch[0] += 10
    log.add({"map": "a"}, 10)
    epoch[0] += 20
    log.finish(30, complete=True)
    data = read(path)
    assert data["total_wall_seconds"] == data["current_invocation_wall_seconds"] == 30
    assert data["cumulative_execution_wall_seconds"] == 90
    assert data["elapsed_since_first_start_seconds"] == 3690
    assert data["invocations"][0] == first
    assert data["invocations"][1]["total_wall_seconds"] == 30
    assert data["invocations"][1]["finished_at"] == data["current_invocation_finished_at"]
    assert data["runs"][0]["invocation"] == 1

    # Repeated writes/finish must not count the current session twice or keep ticking.
    epoch[0] += 500
    log.finish(30, complete=True)
    assert read(path) == data
    log = TimingLog.resume(path, suite="s", arm="parallel", workers=1)
    epoch[0] += 5
    log.finish(5, complete=False)
    assert read(path)["cumulative_execution_wall_seconds"] == 95
    assert read(path)["elapsed_since_first_start_seconds"] == 4195
    assert read(path)["invocations"] == data["invocations"]


def test_parallel_execution_time_is_not_sum_of_lane_times(tmp_path):
    path = tmp_path / "timing.json"
    log = TimingLog.create(path, suite="s", arm="parallel", workers=2)
    log.add({"map": "a", "slot_wall_seconds": 10}, 10)
    log.add({"map": "b", "slot_wall_seconds": 10}, 10)
    log.finish(10, complete=True)
    assert read(path)["cumulative_execution_wall_seconds"] == 10


@pytest.mark.parametrize("durations, expected", [([60, 30], 95), ([60, None], None), ([], None)])
def test_legacy_history_is_recovered_only_when_measured(tmp_path, durations, expected):
    path = tmp_path / "timing.json"
    history = [{"id": str(i), **({"total_wall_seconds": d} if d is not None else {})}
               for i, d in enumerate(durations)]
    path.write_text(json.dumps({"runs": [{"map": "old"}], "invocations": history,
                                "total_wall_seconds": 30}), encoding="utf-8")
    log = TimingLog.resume(path, suite="s", arm="parallel", workers=1)
    log.payload["invocations"].append({"id": "new"})
    log.finish(5, complete=False)
    data = read(path)
    assert data["cumulative_execution_wall_seconds"] == expected
    assert data["elapsed_since_first_start_seconds"] is None
    assert data["first_started_at"] is None
    assert data["invocations"][:-1] == history
    assert data["runs"] == [{"map": "old"}]


def test_crash_snapshot_does_not_claim_an_exact_cumulative_total(tmp_path):
    path = tmp_path / "timing.json"
    log = TimingLog.create(path, suite="s", arm="parallel", workers=1)
    log.add({"map": "a"}, 12)  # No finish; unmeasured time before process death.
    log = TimingLog.resume(path, suite="s", arm="parallel", workers=1)
    log.finish(5, complete=False)
    data = read(path)
    assert data["current_invocation_wall_seconds"] == 5
    assert data["cumulative_execution_wall_seconds"] is None
    assert data["elapsed_since_first_start_seconds"] is not None
