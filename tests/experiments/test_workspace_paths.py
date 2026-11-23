"""Installed resources and runtime outputs must not share a directory."""
import ast
import json
from pathlib import Path

from pbench.cli import experiments as cli
from pbench.experiments import registry


def test_registry_defaults_follow_invocation_directory(tmp_path, monkeypatch):
    # The registry has already been imported: defaults must still follow chdir.
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    registry.write_meta(first / "results" / "a", {"batch_version": 1, "purpose": "first"})
    assert len(registry.list_batches()) == 1
    monkeypatch.chdir(second)
    assert registry.list_batches() == []
    registry.write_meta(second / "results" / "b", {"batch_version": 1, "purpose": "second"})
    assert len(registry.list_batches()) == 1
    assert registry.list_batches()[0]["id"] == "b"
    assert registry.list_batches(first / "results")[0]["id"] == "a"


def test_relocated_registry_lists_records_without_creating_an_index(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    relocated = tmp_path / "archive" / "records"
    registry.write_meta(relocated / "a", {"batch_version": 1, "purpose": "archive"})
    assert registry.list_batches(relocated)[0]["id"] == "a"
    assert not (relocated / "index.jsonl").exists()
    assert not (tmp_path / "results" / "index.jsonl").exists()


def test_cli_can_select_relocated_records_after_subcommand(tmp_path, capsys):
    records = tmp_path / "records"
    registry.write_meta(records / "a", {"batch_version": 1, "purpose": "selected"})
    cli.main(["list", "--results-root", str(records), "--json"])
    assert json.loads(capsys.readouterr().out)[0]["purpose"] == "selected"


def test_experiment_services_never_import_cli_or_test_modules():
    import pbench.experiments

    for path in Path(pbench.experiments.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            assert not any(name.startswith(("pbench.cli", "tests")) for name in names), path


def test_installed_source_identity_has_no_git_dependency(tmp_path, monkeypatch):
    from pbench.experiments import provenance

    package = tmp_path / "installed" / "pbench"
    package.mkdir(parents=True)
    source = package / "__init__.py"
    source.write_text("# installed source\n", encoding="utf-8")
    monkeypatch.setattr(provenance, "source_checkout", lambda: None)
    identity = provenance.source_identity()
    assert identity == {"dirty": None}
    source.write_text("# modified source\n", encoding="utf-8")
    assert provenance.source_identity() == identity
