"""A crashed game's final console read cannot masquerade as a disk failure."""
from types import SimpleNamespace

import pytest

from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.record import BenchmarkRecord


def broken_console_environment(error):
    def fail(*args):
        raise error("game console is closed")

    env = PortalBenchEnv(SimpleNamespace(console=object()), SimpleNamespace(), None)
    env.record = BenchmarkRecord(map_id="test/closed-console")
    env.lifecycle = SimpleNamespace(finalize_current_life=fail, read_session_time=fail)
    env._latest_life_time = 2.5
    return env


@pytest.mark.parametrize("error", [ConnectionError, OSError, TimeoutError, RuntimeError])
def test_disconnected_console_saves_partial_record(tmp_path, error):
    env = broken_console_environment(error)
    assert env.game_time_seconds() == 2.5
    destination = tmp_path / 'events.json'
    assert env.finish(3, destination) == destination
    assert destination.is_file()
    assert env.record.total_finished_play_time() == 2.5


def test_actual_record_write_failure_still_propagates(tmp_path, monkeypatch):
    env = broken_console_environment(ConnectionError)

    def fail(path):
        raise OSError("disk full")

    monkeypatch.setattr(env.record, 'save_json', fail)
    with pytest.raises(OSError, match="disk full"):
        env.finish(3, tmp_path / 'events.json')
