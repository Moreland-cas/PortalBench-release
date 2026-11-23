"""Deployment validates all custom inputs before changing a user's game files."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("install_assets", ROOT / "scripts/install_assets.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def fixture_tree(tmp_path):
    source = tmp_path / "release"
    game = tmp_path / "Portal 2"
    (game / "portal2").mkdir(parents=True)
    (game / "portal2/gameinfo.txt").write_text("game fixture")
    bsp = source / "assets/maps/pbench_maps/chamber/build.bsp"
    bsp.parent.mkdir(parents=True)
    bsp.write_bytes(b"VBSP-test-map")
    manifest = {"map_count": 1, "maps": [{"map_id": "chamber/build",
        "bsp": bsp.relative_to(source).as_posix(), "size_bytes": bsp.stat().st_size,
        "sha256": hashlib.sha256(bsp.read_bytes()).hexdigest()}]}
    (source / "assets/maps/manifest.json").write_text(json.dumps(manifest))
    (source / "vscripts").mkdir()
    (source / "vscripts/mapspawn.nut").write_text("// fixture instrumentation\n")
    return source, game, bsp


def test_dry_run_is_read_only_and_install_is_idempotent(tmp_path):
    source, game, bsp = fixture_tree(tmp_path)
    plan = installer.plan_install(game, root=source)
    before = {p.relative_to(game): p.read_bytes() for p in game.rglob('*') if p.is_file()}
    assert installer.install(plan, dry_run=True, overwrite=False) == 2
    assert before == {p.relative_to(game): p.read_bytes() for p in game.rglob('*') if p.is_file()}
    assert installer.install(plan, dry_run=False, overwrite=False) == 2
    assert (game / "portal2/maps/pbench_maps/chamber/build.bsp").read_bytes() == bsp.read_bytes()
    assert installer.install(plan, dry_run=False, overwrite=False) == 0


def test_invalid_bsp_fails_before_any_installation(tmp_path):
    source, game, bsp = fixture_tree(tmp_path)
    bsp.write_bytes(b"VBSP-corrupted")
    with pytest.raises(ValueError, match="mismatch"):
        installer.plan_install(game, root=source)
    assert not (game / "portal2/maps").exists()


def test_conflicting_vscript_prevents_partial_map_installation(tmp_path):
    source, game, _ = fixture_tree(tmp_path)
    target = game / "portal2/scripts/vscripts/mapspawn.nut"
    target.parent.mkdir(parents=True)
    target.write_text("// user modifications")
    plan = installer.plan_install(game, root=source)
    with pytest.raises(ValueError, match="existing file differs"):
        installer.install(plan, dry_run=False, overwrite=False)
    assert target.read_text() == "// user modifications"
    assert not (game / "portal2/maps").exists()


def test_manifest_cannot_copy_files_outside_the_map_archive(tmp_path):
    source, game, _ = fixture_tree(tmp_path)
    path = source / "assets/maps/manifest.json"
    data = json.loads(path.read_text())
    data["maps"][0]["bsp"] = "../other.bsp"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="invalid BSP path"):
        installer.plan_install(game, root=source)
