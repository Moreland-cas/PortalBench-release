# Custom chamber assets

The source attachment contains the [manifest](manifest.json) and the 128 YAML
specifications. The 128 large BSP files are supplied in a separate map attachment,
independently of the Portal 2 game installation.

Use the separate `PortalBench-maps.zip` attachment. It is not included in
`PortalBench-source.zip`. Live testing requires both attachments; offline tests
and configuration dry runs need only the source ZIP. If the map attachment is
missing from the supplied materials, live chamber testing cannot proceed.
Do not substitute other BSPs with
similar names: entity indices and geometry must match the released annotations.

The [archive metadata](archive.json) records the prepared bundle:

- File: `PortalBench-maps.zip` (188,434,332 bytes).
- SHA-256: `43337b79e6c2563b31b6ec3bf2bb323c0003ddfa42e2ef90962604dac7c22e82`.
- Contents: 128 BSPs, manifest, asset instructions, and license; no game binaries.

Verify and extract after placing the map attachment in the extracted source root:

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
