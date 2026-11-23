# Custom chamber assets

Git contains the [manifest](manifest.json) and the 128 YAML specifications.
The 128 large BSP files are **not tracked by Git or Git LFS**. They are kept
separate from the Portal 2 game installation.

`PortalBench-maps.zip` must be supplied as a separate anonymous artifact; it is
not included in the anonymous source ZIP. This code snapshot does not yet contain
an anonymous map-download URL. Until that link is supplied alongside the review
materials, reviewers can run offline tests and dry runs but cannot obtain the
BSPs through this code snapshot alone. Live testing needs the map archive.
No author-owned repository or account link is required by these instructions.
Do not substitute other BSPs with
similar names: entity indices and geometry must match the released annotations.

The [archive metadata](archive.json) records the prepared bundle:

- File: `PortalBench-maps.zip` (188,434,332 bytes).
- SHA-256: `43337b79e6c2563b31b6ec3bf2bb323c0003ddfa42e2ef90962604dac7c22e82`.
- Contents: 128 BSPs, manifest, asset instructions, and license; no game binaries.

Verify and extract after downloading to your checkout root:

```powershell
Get-FileHash .\PortalBench-maps.zip -Algorithm SHA256
Expand-Archive .\PortalBench-maps.zip -DestinationPath .\assets\maps
```

```sh
sha256sum PortalBench-maps.zip
unzip PortalBench-maps.zip -d assets/maps
```

Only continue when the SHA-256 matches. If replacing an earlier map bundle,
review extraction conflicts and keep code, specifications, and BSP versions
together; the installer also checks every BSP against `manifest.json`.

Extract the map-only archive so this source checkout contains:

```text
assets/maps/
  manifest.json
  pbench_maps/
    <chamber-id>/
      <build-id>.bsp
```

Then run `python scripts/install_assets.py --game-dir "/path/to/Portal 2" --dry-run`
and repeat without `--dry-run` to deploy. Each BSP is verified against the
manifest before installation. Portal 2 itself must be purchased separately.
