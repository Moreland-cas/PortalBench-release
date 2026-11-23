# Released map sets

The release contains exactly 128 YAML specifications. Matching custom BSPs are
provided separately. All chambers are evaluation tasks; there is no training split.

| File | Members |
| --- | --- |
| [all128_v3.yaml](all128_v3.yaml) | All 128 chambers |
| [easy85_v3.yaml](easy85_v3.yaml) | 85 Easy chambers |
| [medium43_v3.yaml](medium43_v3.yaml) | 43 Medium chambers |
| [difficulties.yaml](difficulties.yaml) | Aliases used by `--difficulty` |

Easy and Medium are disjoint and their union equals All128. The grouping is an
author-defined qualitative classification, not a function of model scores.
The Hard alias is unregistered and fails explicitly.

Use `--difficulty easy`, `--difficulty medium`, or
`--appoint-map-list pbench/configs/map_sets/all128_v3.yaml`. These selectors are
mutually exclusive with the per-invocation random sampling option.

The [asset manifest](../../../assets/maps/manifest.json) maps each specification
to its BSP and checksum. See [installation](../../../docs/installation.md).
