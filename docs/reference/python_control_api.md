# PortalBench game control Python API

This document defines the supported Python boundary for controlling Portal 2.
The stable imports come from `pbench.control`; callers should not import
private helpers from `pbench.control.controller` or reach into `PortalRuntime`'s
`_pcontrol` and `_pconsole` attributes.

## Creating a controller

Create or attach the single cross-platform runtime, then ask it for the
core game controller:

```python
from pbench.env.runtime import PortalRuntime
from pbench.control.grounded_control import GroundedController

runtime = PortalRuntime(game_cfg)
try:
    controller = runtime.create_game_controller()
    extended = GroundedController(controller)
    result = extended.traverse_portal("blue")
    if not result.ok:
        print(result.reason)
finally:
    runtime.close()
```

Native Portal pause/unpause remains the default. `PortalRuntime` uses the
optional Linux SpeedHack backend only when `use_speedhack=True` is explicitly
configured.

## Public imports

The supported import surface is declared by `pbench.control.__all__` and
includes:

- runtime API: `GameController`, `ControlConfig`, `ControlResult`;
- identity/state types: `PlayerPose`, `EntityRef`, `InstanceRef`;
- projection types: `ProjectedInstance`, `InstanceProjectionResult`,
  `InstanceVisibilityMode`;
- point aliases: `Point2`, `Point3`;
- instance capabilities: `SUPPORTED_INSTANCE_CLASSNAMES`,
  `DEFAULT_INSTANCE_CLASSNAMES`;
- action API: `Action`, `ActionSpec`, `ActionExecutor`,
  `EGOCENTRIC_ACTION_SPECS` and `EGOCENTRIC_ACTION_NAMES`;
- timed input: `InputSequence` and `TimedInputExecutor`.

`ExecutionContext` and `ExecutionStopped` provide an optional shared execution
deadline for direct Python calls. Activate a context around synchronous calls
to share one absolute monotonic deadline across all composite stages; budget
expiry or cancellation raises `ExecutionStopped` through direct calls. Agent
dispatch converts it into an unsuccessful `ControlResult`. Cleanup releases
inputs regardless of context expiry. See [shared execution budget](control_execution.md#shared-execution-budget).

Import `GroundedController` from `pbench.control.grounded_control` when composite
skills are required. Catalog membership is explicit: adding a controller helper
does not expose it to the agent. Deprecated controller names, module paths and
factory aliases are not supported.

## Result and error conventions

Public control operations follow these rules:

1. Invalid caller input raises `TypeError` or `ValueError`. Examples include an
   invalid portal color, malformed point, negative duration, unsupported
   direction, or conflicting identity aliases.
2. A valid request that cannot be completed in the current game state returns
   `ControlResult(ok=False, reason=...)`. Examples include no nearby cube, a
   failed ray cast, an unreachable target, or a closed-loop timeout handled by
   the operation.
3. Malformed console/VScript responses and unavailable runtime infrastructure
   raise `RuntimeError` or `TimeoutError`; these indicate integration failure,
   not an ordinary unsuccessful action.
4. Successful state-changing actions return `ControlResult(ok=True, ...)`.
   Query methods return their documented typed value instead.

Do not treat a non-empty `reason` as failure; always check `result.ok`.

## Python capability families

The methods below are Python capabilities. Agent action membership is separately
defined by `EGOCENTRIC_ACTION_NAMES` and the grounded action catalog. Use the
core `controller` for core methods and `extended` for grounded composite methods.
Portal traversal, selected-object interaction and placement belong to
`GroundedController`; see [control interfaces](control_execution.md) for ownership.
Current benchmark actions and their internal backends are retained, together
with the explicitly retained `align_pose` Python helper. Retired manual-only
actions are listed in [portal and action cleanup notes](observation_and_action_protocol.md#portal-annotations).

### View and aiming

- `level_view`
- `face_point`
- `aim_at_entity`
- `turn`
- `aim_at` (world-space Python helper)
- `aim_at_image_point`

Normalized image coordinates use the uncropped current game frame, with
`(0, 0)` at the top-left and `(1, 1)` at the bottom-right.

### Movement and posture

- `crouch`
- `uncrouch`
- `move_to`
- `align_pose` (retained Python helper; not exposed as an agent action)
- `move_to_image_point`

`move_to(point, terminal_condition=..., stop_on_arrival=False)` releases keys
on entering the arrival region, preserving momentum for composite stages.
Set `stop_on_arrival=True` to require arrival and low horizontal speed together;
ordinary `move_to_image_point` uses this mode. It turns toward the target first,
then walks straight toward it and waits for arrival and settling.

`align_pose(..., stop_on_arrival=False)` allows position/view alignment
without waiting for rest; its default retains a released-key stability check.
It adjusts position and view together using WASD and mouse input.

`traverse_door` attempts to cross the selected door and ends the round for
fresh observation.

### Waiting

- `wait(seconds)`

Waits for the specified wall time without changing input or pause state; zero
is a no-op. Direct callers retain existing held inputs and own resume/pause.
The benchmark environment resumes during the action and pauses afterward;
its dispatcher caps the wait to the remaining budget.

### Portals

These composite methods require `GroundedController` (`extended` in the examples).

- `fire_portal_at`
- `traverse_portal`

Example:

```python
result = extended.fire_portal_at(
    (0.62, 0.41),
    "blue",
)
```

### Buttons, cubes, and turrets

- `step_on_floor_button`
- `approach_and_press_button`
- `pickup_cube`
- `pickup_turret`
- `drop_turret_from_height`
- `place_cube_on_button`

Internal backends accepting an entity use `EntityRef` or its mapping representation:

```python
from pbench.control import EntityRef
from pbench.control.grounded_control import GroundedController

extended = GroundedController(controller)
result = extended.pickup_cube(EntityRef(targetname="cube-1"))
result = extended.pickup_cube({"entity_index": 38})
```

At least one of `targetname` or `entity_index` is required. A non-empty
`targetname` takes precedence.

## Query and projection APIs

Queries include `read_pose`, `get_center`,
`get_entity_classname`, `get_world_bbox_corners`, `get_portal_color`,
`get_portal_transform`, `is_portal_traversable`, and
`world_point_from_image_point`. Portal detector queries return `None` on timeout
so unavailable evidence is distinct from a confirmed negative answer.

The supported instance pipeline is:

```text
find_visible_instance_entities
  -> project_instance_bboxes / project_instance_bbox
  -> draw_instance_bboxes
```

`get_perception((width, height))` wraps the discovery and projection
steps in one JSON-compatible result containing an `snapshot_id` and, for every
visible object, a `bbox_label`, structured `entity_info`, and normalized
3-D bbox `segments`:

```json
{
  "snapshot_id": "...",
  "image_size": [1280, 720],
  "objects": [
    {
      "bbox_label": 1,
      "entity_info": {
        "targetname": "cube-1",
        "entity_index": 38,
        "prop_class": "prop_weighted_cube",
        "semantic_class": "weighted_cube"
      },
      "segments": [[[0.2, 0.3], [0.4, 0.3]]]
    }
  ]
}
```

`bbox_label` is unique only within its `snapshot_id`. The segmentation
result also includes `head_pose` (`position`, `forward`, `up`), the actual
`horizontal_fov_degrees` and `vertical_fov_degrees` for the requested image
aspect ratio, and each visible
object's compact `bbox_3d` (`center`, three `half_axes`), all in Source world
coordinates. These use the same camera/geometry snapshot as projection. Box
corners are `center +/- a +/- b +/- c` for the three half-axis vectors;
positions/half axes are rounded to 0.001 units, and unit head directions to
0.000001. The benchmark exposes these fields as part of perception.
The segmentation
methods filter, clip, and project OBB edges in Python. VScript supplies a camera
and geometry snapshot and performs the requested surface-sample ray traces. The older
standalone `project_instance_bbox(es)` methods still project in VScript.
`draw_instance_bboxes(...)` draws the original projected 3-D OBB edges by
default; pass `draw_bbox_type="2d"` for the axis-aligned 2-D envelope. The manual
query panel and map workbench also default to 3-D overlays. Both box formats
remain in query data; rendering mode does not change the returned geometry.

The canonical query names are `get_perception` and `get_scene_perception`:
they return structured visible objects and head pose, not pixel segmentation.

`SUPPORTED_INSTANCE_CLASSNAMES` is the authoritative list of supported Source
classnames. `DEFAULT_INSTANCE_CLASSNAMES` omits the player but otherwise
defines the default discovery set.

### YAML scene segmentation

`get_perception` discovers live entities by supported Source classname and
does not require a map YAML. `get_scene_perception` uses the map registry
populated by `BenchmarkLifecycle.init_pbench`:

```python
segmentation = controller.get_scene_perception(
    (1280, 720),
    classnames=("prop_weighted_cube", "prop_floor_button"),
    batch_size=8,
)
```

Both return the same observation structure and update the controller's latest
frame-object snapshot. These are projected OBB annotations, not pixel masks.
The scene API includes YAML-registered entities even when absent from `seen`,
plus runtime-discovered cubes, monster boxes, turrets, portals, projected walls,
`trigger_hurt`, `trigger_portal_cleanser`, and `trigger_tractorbeam` entities.
`get_scene_perception` includes registered `pbench_plane` surfaces as thin boxes.
It includes registered `pbench_volume` regions only with `include_volumes=True`;
this discloses all registered volumes, rather than selecting individual subgoals.
`get_perception` does not expose scene layout or volume annotations. Explicit
classname selection cannot bypass these annotation-channel rules. Seen geometry is unchanged.
`get_scene_perception(include_layout=True)` adds a `layout_3d` block: one
compact world box per snapshot member — unfiltered by the visibility trace,
excluded only by spec `active_when` gating and not by the seen entrance gate —
plus the head pose. Volumes
join it only through `include_volumes`, as with the projected objects.

The VScript `PBench.MapEntity` registry owns entity handles, resolution status,
and retry timing. `FinishSpec()` prebinds records, and Seen and scene segmentation
share `MapEntity.Resolve(targetname)`. Valid handles bypass lookup; missing or
invalid handles normally use a 0.5-second game-time retry interval. Segmentation
explicitly retries missing registered assets even while paused. Name lookup,
configured index fallback, and unique-class fallback retain the previous Seen
resolution behavior. Re-registering a map clears records and advances the
registry generation. A scene query spanning a registry reset fails without
publishing a partial frame.

Map records also own world-space OBB assets. Normalization assigns a
`geometry_policy`, which can be overridden on an entity in YAML:

| Policy | Default assets | Observation behavior |
| --- | --- | --- |
| `static` | Cube droppers, gel droppers, entrance/exit doors, faith plates, emitters/catchers/relays, all buttons | Cache world corners until rebinding/reset |
| `moving` | Glass/angle/flip panels, stairs, piston/lift platforms, other generic props | Reuse identity and refresh world corners |
| `volatile` | Cubes, turrets, portals, laser/fizzler/beam fields, projected walls | Discover the current class population and refresh geometry |

Cube-dropper aliases distinguish static `prop_dynamic` models from moving glass
panels. Volatile classes are always discovered, including objects not in YAML.
Portal discovery uses the VScript-owned `Portal.State.by_color` snapshot, with a
synchronous bootstrap for untracked colors. `PortalSnapshotClient` requests one
concurrent detector batch before capture; Python does not classify portals or
push truth back into VScript. Native placement and fizzle events supply lifecycle
evidence: raw detector touch alone cannot distinguish a visible single portal
from a fizzler-cleared remnant. Late attachment to an unlinked portal therefore
leaves presence unknown. A confirmed linked sample records `lifecycle=observed`;
later loss of the other portal preserves presence while the same handle and
transform still produce positive touch. Negative samples, completed samples with
unavailable detectors, or changed transforms discard
that proof, and native fizzle evidence overrides positive contact. Timeout or cancellation
clears current presence, link and touch results but retains placed/observed lifecycle
evidence. A subsequent positive touch on the same handle and unchanged transform
can confirm presence again. Unknown presence or link state yields the
`uncertain_portal` class, while confirmed negative presence suppresses a candidate. The sample is
recent, not guaranteed to match the paused RGB frame tick exactly. See the
[engine validation procedure](observation_and_action_protocol.md#portal-annotations) for ghost semantics.
Other fields are enumerated by their actual Source classname;
enumeration reflects entity presence, not a universal enabled-state filter.
Segmentation includes `trigger_hurt` and `trigger_portal_cleanser` only when
their targetname starts with `barrierhazard`, the puzzle-maker barrier naming
convention. Unnamed goo volumes, piston lift helper cleansers, and other names
are excluded, including explicitly requested classname queries. Custom-named
laser fields and fizzlers are not recognized by this heuristic; it does not
check whether a barrier is currently enabled.

One observation reads the camera once, batches geometry transfer, filters in
Python, then sends entity IDs and at most eight world-space surface samples
per entity for ray tracing. Samples cover the frustum-clipped screen projection,
starting at its interior center and spreading across the remaining region.
Static corners are omitted after a successful synchronization. Cache identity
includes registry epoch/generation and geometry revision; failed transactions
never publish partial observations or caches. Game-time rollback invalidates
the Python cache. The client retains at most eight class-filter caches.

`batch_size` defaults to 8 and bounds geometry work; trace requests are also
capped at 16 entities and a serialized payload of 400 characters to fit
Source's console input limit. The VM retains only
one active snapshot; overlapping clients receive an expiration error. Keep the
game paused for consistent geometry and occlusion across batches. The APIs do
not unpause, and Workbench verifies pause before and after the whole operation.
The default `all_corners` mode now tests surface samples, stopping at the first
clear ray. Explicit `nearest_corner` retains the legacy single-corner behavior.
Both use an 8-unit trace endpoint tolerance; no visibility is cached.
3D drawing still projects the original 12 OBB edges. Each segmentation object
also includes `bbox_2d` as normalized `[left, top, right, bottom]`, computed
from the frustum-clipped OBB faces, not the remaining wireframe edges.
2D drawing uses this face envelope. A visible box whose faces
cover the view but whose edges are all outside it is returned with empty
`segments`, but still has a drawable `bbox_2d`. Finite sampling can still miss
small exposed regions.
Segmentation does not mark Seen tasks complete or use Seen gates.

Seen runs entirely inside VScript. Direct visibility clips entity OBB faces,
annotated planes, or volume faces to the camera frustum and tests at most eight
screen-distributed surface samples, stopping at the first clear ray. Existing
transparent collision tracing and Seen endpoint tolerance are retained.
`PBench.Seen.AllowPortalVisibility` defaults to `false`: portal contexts and
portal rays are skipped. Setting it to `true` enables the retained legacy
through-portal point fallback; it does not yet use portal-window surface sampling.
Seen gates, completed-target skipping, and tick frequency are unchanged.

See [the live cache checks](../usage.md#tests)
for game-side verification.

## Entity identity

`targetname` is the only supported entity name spelling in Python, JSON,
map YAML, and VScript. Projection lookups use `instance_id_to_targetname`.
Old `target_name` keywords and mapping fields are rejected. Existing run
artifacts are not rewritten; restart tools after updating Python and VScript.

## Execution actions and benchmark records

Python high-level actions are control commands. They are recorded by the agent
runner for reproducibility and supplied through the `action_feedback.last_actions` list
of the following observation, but they are not emitted as VScript
benchmark events and are not used as ground-truth action-efficiency labels.

VScript emits canonical device/world events, seen objects, progress, effort
snapshots, and lifecycle events. Python derives once-only benchmark triggers
by matching those events against the frozen map spec. These records describe
game state without assigning a canonical minimal action sequence to a solution.

## Optional VLM and parallel evaluation

The environment action interface derives its allowed action catalog from the unified
egocentric catalog in `pbench.control.actions` and optional grounded skills
in `pbench.control.grounded_control`. `agent_output.grounded_control` selects
the agent catalog; manual tools and replay can also use grounded skills; see
[control interfaces](control_execution.md). The VLM cannot invent a separate action name
or dispatch an arbitrary controller method.

For parallel evaluation, use `allocate_parallel_slots(count)` and
`make_runtime(...)` from `pbench.env.parallel` to create an isolated
`PortalRuntime` per worker, then pass that runtime plus an
`ExperimentConfig` to `pbench.experiments.runner.run_experiment`. The required map
YAML is loaded through `BenchmarkLifecycle`, including the synchronized map
transition and VScript bootstrap. `PortalBenchEnv` owns structured observation
preparation, including the preceding action result. Python owns the baseline
deadline; VScript
retains life timing but does not start its optional timeout timer. The worker
retains ownership and must close its runtime in `finally`.

## Agent-facing protocol

Agent observations, coordinates, visible-ID target permissions, feedback and
portal-color traversal exceptions are defined in the [Agent Protocol](observation_and_action_protocol.md).
Raw Python/debug selectors are separate from the agent-facing schema.
Experimental conditions and the scope of the control ablation are defined in
[experiment design](../usage.md#evaluation-tracks).

### Movement distance settings

Arrival tolerance, interaction approach distance, placement approach distance
and portal stand-off serve different purposes. Python helpers expose the
corresponding settings where applicable; exact defaults are maintained in the
control profile. See the [configuration reference](../../pbench/configs/README.md).
