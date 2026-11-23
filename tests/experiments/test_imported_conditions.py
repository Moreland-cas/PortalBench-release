"""Imported runs resolve their actual config even when config hashes coincide."""
from copy import deepcopy
import json

import pytest

from pbench.experiments.storage import attempt_context, batch_revision, invocation_conditions
from pbench.experiments.supervision import RunIntegrityError


def test_imported_invocation_preserves_source_with_same_config_hash(tmp_path):
    original = {'id': 'parent', 'config': {'run': {'max_interactions': 300}},
                'max_interactions': 300, 'source': {'source_sha256': 'old-source'},
                'scientific_config_sha256': 'same-hash', 'maps': [{'map': 'map.yaml'}]}
    snapshot = deepcopy(original)
    snapshot['source'] = {'source_sha256': 'new-source'}
    meta = dict(original, execution_revisions={'imported': snapshot})
    (tmp_path / 'experiment.json').write_text(json.dumps(meta))
    (tmp_path / 'invocations').mkdir()
    (tmp_path / 'invocations/imported.json').write_text(json.dumps(
        {'id': 'imported', 'batch_id': 'parent', 'maps': ['map.yaml']}))
    attempt = {'batch_id': 'parent', 'invocation_id': 'imported',
               'invocation_sha256': 'hash', 'map': 'map.yaml',
               'map_path': 'maps/map.yaml', 'run_id': 'original-run'}
    path = tmp_path / 'attempt.json'
    path.write_text(json.dumps(attempt))
    _, actual, _, _ = attempt_context(path, records_dir=tmp_path)
    assert batch_revision(actual, 'same-hash')[1]['source_sha256'] == 'new-source'
    assert invocation_conditions(meta, 'historical')['source']['source_sha256'] == 'old-source'
    assert meta['source']['source_sha256'] == 'old-source'


def test_imported_snapshot_cannot_hide_changed_budget():
    meta = {'execution_revisions': {'imported': {
        'config': {'run': {'max_interactions': 100}}, 'max_interactions': 300}}}
    with pytest.raises(RunIntegrityError, match='budgets changed'):
        invocation_conditions(meta, 'imported')
