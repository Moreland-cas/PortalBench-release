"""Shared persistence guarantees used by sessions, workers and batch records."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier, Lock

from pbench.io import atomic_write_json


def test_paths_are_serialized_explicitly(tmp_path):
    target = tmp_path / "record.json"
    atomic_write_json(target, {"path": tmp_path / "events.json"})
    assert json.loads(target.read_text(encoding="utf-8"))["path"] == str(tmp_path / "events.json")


def test_concurrent_staging_uses_distinct_temporary_files(tmp_path, monkeypatch):
    import pbench.io.persistence as persistence
    target = tmp_path / "record.json"
    replace = persistence.os.replace
    rendezvous = Barrier(2)
    ownership = Lock()
    temporaries = []

    def replace_together(source, destination):
        temporaries.append(Path(source))
        rendezvous.wait(timeout=10)
        # Shared destination updates still need ownership (including on Windows).
        # Staging overlaps so a fixed .tmp name would collide before this lock.
        with ownership:
            replace(source, destination)

    monkeypatch.setattr(persistence.os, "replace", replace_together)
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda n: atomic_write_json(target, {"writer": n}), [1, 2]))
    assert len(set(temporaries)) == 2
    assert json.loads(target.read_text(encoding="utf-8")) in ({"writer": 1}, {"writer": 2})
    assert list(tmp_path.iterdir()) == [target]
