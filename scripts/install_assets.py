"""Verify and deploy custom chambers and VScript into a user-owned Portal 2 copy."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[1]


def plan_install(game_dir: Path, *, root: Path = ROOT) -> list[tuple[Path, Path]]:
    root = root.resolve()
    game_content = game_dir.expanduser().resolve() / "portal2"
    if not (game_content / "gameinfo.txt").is_file():
        raise ValueError("--game-dir must name your Portal 2 installation, containing portal2/gameinfo.txt")
    manifest = json.loads((root / "assets/maps/manifest.json").read_text(encoding="utf-8"))
    rows = manifest["maps"]
    if not rows or len(rows) != manifest["map_count"]:
        raise ValueError("invalid map manifest count")
    if len({row["map_id"] for row in rows}) != len(rows):
        raise ValueError("duplicate map IDs in manifest")
    plan = []
    for row in rows:
        source = (root / row["bsp"]).resolve()
        map_root = root / "assets/maps/pbench_maps"
        if not source.is_relative_to(map_root.resolve()) or source.suffix != ".bsp":
            raise ValueError(f"invalid BSP path in manifest: {row['bsp']}")
        if not source.is_file():
            raise ValueError(f"missing custom BSP: {row['bsp']}; obtain the separate map archive (assets/maps/README.md)")
        content = source.read_bytes()
        if (content[:4] != b"VBSP" or len(content) != row["size_bytes"]
                or hashlib.sha256(content).hexdigest() != row["sha256"]):
            raise ValueError(f"BSP checksum or format mismatch: {row['bsp']}")
        target = game_content / "maps/pbench_maps" / source.relative_to(map_root.resolve())
        plan.append((source, target))
    script_root = root / "vscripts"
    for source in sorted(script_root.rglob("*.nut")):
        plan.append((source, game_content / "scripts/vscripts" / source.relative_to(script_root)))
    if not any(target.name == "mapspawn.nut" for _, target in plan):
        raise ValueError("VScript instrumentation is missing mapspawn.nut")
    for _, target in plan:
        if not target.resolve().is_relative_to(game_content):
            raise ValueError(f"installation target leaves game directory: {target}")
    return plan


def install(plan: list[tuple[Path, Path]], *, dry_run: bool, overwrite: bool) -> int:
    pending = []
    for source, target in plan:
        if target.is_file() and target.read_bytes() == source.read_bytes():
            continue
        if target.exists() and not overwrite:
            raise ValueError(f"existing file differs: {target}; back it up and use --overwrite if replacement is intended")
        pending.append((source, target))
    if not dry_run:
        for source, target in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return len(pending)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs and conflicts without writing into the game.")
    parser.add_argument("--overwrite", action="store_true", help="Explicitly replace conflicting benchmark files; back up local edits first.")
    args = parser.parse_args(argv)
    try:
        plan = plan_install(args.game_dir)
        count = install(plan, dry_run=args.dry_run, overwrite=args.overwrite)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"Asset installation failed: {exc}\n")
    print(f"{'Validated' if args.dry_run else 'Installed'} {len(plan)} asset files; {count} {'would change' if args.dry_run else 'changed'}.")


if __name__ == "__main__":
    main()
