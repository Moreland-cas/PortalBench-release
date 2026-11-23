"""Resolve synthetic batch maps from each test's temporary repository."""
import pytest


@pytest.fixture(autouse=True)
def synthetic_repository_maps(tmp_path, monkeypatch):
    from pbench.maps.core import map_spec
    from tests.support import batch

    repository = tmp_path / "repository-specs"
    monkeypatch.setattr(batch, "REPOSITORY_MAPS", repository)

    original = map_spec.map_id_to_spec_path

    def resolve(map_id):
        candidate = repository / f"{map_id}.yaml"
        return candidate if candidate.is_file() else original(map_id)

    monkeypatch.setattr(map_spec, "map_id_to_spec_path", resolve)
