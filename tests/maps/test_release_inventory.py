"""Public map lists, canonical annotations, and downloadable assets agree."""
import json
from pathlib import Path

import yaml

from pbench.maps.core.map_spec import map_identity_from_yaml


ROOT = Path(__file__).resolve().parents[2]


def test_release_inventory_has_no_extra_maps_or_missing_asset_entries():
    sets = ROOT / "pbench/configs/map_sets"
    load = lambda name: yaml.safe_load((sets / name).read_text(encoding="utf-8"))
    all_maps = load("all128_v3.yaml")
    easy = load("easy85_v3.yaml")
    medium = load("medium43_v3.yaml")
    assert len(all_maps) == len(set(all_maps)) == 128
    assert len(easy) == len(set(easy)) == 85
    assert len(medium) == len(set(medium)) == 43
    assert set(easy).isdisjoint(medium)
    assert set(easy) | set(medium) == set(all_maps)
    specs = ROOT / "pbench/maps/specs"
    assert {p.name for p in specs.glob("*.yaml")} == set(all_maps)
    manifest = json.loads((ROOT / "assets/maps/manifest.json").read_text())
    assert manifest["map_count"] == len(manifest["maps"]) == 128
    assert {row["spec"] for row in manifest["maps"]} == {f"pbench/maps/specs/{name}" for name in all_maps}
    assert len({row["map_id"] for row in manifest["maps"]}) == 128
    for row in manifest["maps"]:
        logical, source = map_identity_from_yaml(ROOT / row["spec"])
        assert row["map_id"] == logical
        assert row["bsp"] == f"assets/maps/{source}.bsp"
        assert len(row["sha256"]) == 64 and row["size_bytes"] > 0
