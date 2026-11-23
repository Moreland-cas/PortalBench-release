# Session recording

This reference owns the saved event, manifest and observation formats.
For directory layout and result selection, see [experiment management](../usage.md).

## Session schema example

Build a schema-4 payload from the current record type and an actual normalized
map. This example runs offline
from a checkout root and creates an empty diagnostic session; it does not claim
that any game interaction or physical validation has occurred.

```python
from pathlib import Path
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.maps.core.map_spec import load_map_spec

map_path = Path("pbench/maps/specs/10704235264380779382_1770609788.yaml")
spec = load_map_spec("10704235264380779382/1770609788", path=map_path)
record = BenchmarkRecord(
    map_id=spec["map_id"], map_spec=spec, map_spec_path=map_path,
)
payload = record.to_dict()
assert payload["schema_version"] == 4
assert "map_spec" not in payload
```

The top level contains `schema_version`, `run` and `lives`. Each life records `life_id`,
`time_start`, `time_end`, `events`, `seen` and optional `effort_end`.
`run` carries `run_id`, `map_id`, `created_time` and `time_limit_seconds`.
New records omit `run.map_spec_path`; legacy records may contain it.
The session schema version is separate from
the map YAML schema version, model protocol version and manifest schema version.

## Map inputs for evaluation

Session logs do not store map specifications. Offline evaluation resolves
`run.map_id` in `pbench/maps/specs` and uses the current repository annotations.
Legacy embedded `map_spec` and `run.map_spec_path` fields are ignored. Missing
repository YAML is an error. Editing annotations can change re-evaluated scores;
this does not establish which annotations a historical run originally used.
New evaluation records identify `run.metadata.map_spec_source` as `repository`.

During gameplay, the map is loaded once into memory and reused after death.
Start a new session to apply edited annotations to gameplay.

Neither batches nor individual runs copy the input YAML into their output
directories. The record's in-memory `map_spec_path` selects the input to load;
it is not serialized as a reference to a run-local `map.yaml`. Audit logs record
the source YAML's relative path.
Explicit `map_spec` arguments to in-memory evaluation
remain intentional overrides and are labeled `explicit` in evaluation metadata.

To remove snapshots from existing local logs, run
`python -m scripts.remove_logged_map_specs run-data` for a preview, then add
`--apply`. The utility verifies that all referenced map IDs resolve in the
current repository before rewriting session files atomically. It preserves game
events and existing saved scores; those scores change only when re-evaluated.

Baseline runs save `manifest.json` before environment preparation. Manifest schema
version 5 records batch and invocation identities.
Batch conditions live once in `results/<batch-id>/experiment.json["config"]`;
runtime and machine metadata live once per launch in `invocations/<id>.json`.
Standalone runs embed `experiment` and `runtime` directly in their manifest.
Known credential fields are redacted. Readers validate batch, invocation, map
and run identities, file structure and budget consistency.

The manifest also records supervision mode, source dirty state, benchmark profile
version and agent protocol version. Experimental checksums and Git commit hashes
are no longer computed or recorded. Configuration contents, original invocation
IDs retain configuration context. Map annotations come from the current repository.
Batch results schema version 3 includes one experiment and its invocation records so exported
scores remain auditable without raw attempts. See [Batch management](../usage.md).
The attempt record, manifest, session and every audit-log line share one `run_id`.
Standalone runs generate it at start; the batch manager assigns it before launch.
Offline evaluation accepts schema-4 sessions without checksum metadata.
Earlier session schemas are unsupported.

## Final session persistence

Game events and life state are accumulated in memory and saved to `events.json`
when a session finishes. Final session files are written to a temporary file in
the same directory, flushed and fsynced, then atomically replaced. A failed
serialization or replacement leaves an existing session file intact.
Sessions, manifests, scheduler records and batch snapshots use the same
`pbench.io.atomic_write_json` primitive, with unique temporary filenames.
Only `Path` values receive automatic JSON conversion; unsupported values fail
instead of being silently stringified. Batch ownership still serializes updates
to shared state.

Baseline runs retain model, action and error records in `decisions.jsonl`.
Failure classification uses model errors, the active execution phase and
`run_end`; the suite scheduler also identifies missing terminal records and
worker failures. These checks do not depend on an event recovery journal.
A caught failure attempts to save the partial session for diagnosis. A hard
process or machine failure may lose unsaved game events; the run remains
abnormal and must be handled according to the experiment's failure policy.
There is no journal replay or interrupted-session recovery command.

## Effort and call attribution

Each private gameplay event receives Python's `completed_model_calls` counter;
progress events retain it for progress-versus-call analysis. Complete invalid
returns consume this counter; transport failures do not. This metadata is not
included in the public anonymous event projection.

Each life's `effort_end` holds its terminal engine snapshot. Death events already
carry the old life's effort before counters reset; normal shutdown captures
`Runtime.SessionTimeJson().effort` while paused. Baseline, human control and
workbench shutdown use the same lifecycle finalization. Missing snapshots stay
missing; a crash does not turn a last-milestone snapshot into a full-run total.

The `velocity_trapezoid_v2` path integrates engine speed, so portal coordinate
jumps are excluded without filtering fast travel. Position-delta distance is a
separate diagnostic. Snapshot version, sample counts and missing intervals let
evaluation distinguish whole-run totals from incomplete telemetry.

## Observation artifacts

Each decision's raw observation frame is saved as
`rgb_images/life{life_id:03d}_step{env_step:06d}.jpg`, named by the same frame
key the `images` manifest uses. Frames are JPEG and never carry labels or
boxes. Model RGB attachments with frame metadata are rendered from these frames
in memory at request time and are not persisted. Semantic box overlays are
supervisor views, not additional model images. Both views use the shared renderer;
model-request traces reference them by `{life_id, env_step, kind}`. When
perception is enabled, the controller's full-precision segmentation for each
frame is stored under `perception/` with the same frame stem as
`life{life_id:03d}_step{env_step:06d}.perception.json`, retaining the raw
entity identities, excluded semantic classes, and unrounded geometry that the
public observation payload trims. Any model attachment can be re-rendered from
a frame and its perception sidecar with the shared renderer.


### Recording ownership

`ExpRunner` owns `RunRecorder`, which writes `decisions.jsonl`, `rgb_images/`
and raw `perception/` sidecars. The environment produces current observations;
its `BenchmarkRecord` maintains event/life state rather than an RGB archive.
Full image history is available to offline evaluation and replay only.
The default harness maintains separate bounded RGB snapshots and never loads
its image memory from recorder paths. Logging success or failure therefore does
not change which historical frames the agent can retain or recall.
