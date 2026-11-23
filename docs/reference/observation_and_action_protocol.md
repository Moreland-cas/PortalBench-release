# Observation and action protocol (v109)

v109 names the unconfirmed portal semantic class `uncertain_portal`.
Portal annotations distinguish confirmed linked, confirmed present but
unlinked, unknown, and confirmed absent. Portal events describe transitions at
their timestamps. Observation and action schemas are unchanged. The default
harness retains the single-JSON response contract introduced in v103; all
explanations belong inside JSON fields, with no surrounding commentary.

This reference defines public fields, coordinates, object identities, targeting and
execution feedback. [Environment protocol](environment_protocol.md) owns task,
interaction-budget and termination rules. [Default harness](default_agent_harness.md)
owns model messages, notebook state and output parsing; [model requests](model_requests_and_diagnostics.md)
owns transport, timeout and retry behavior.

Public names are `perception`, `obj_global_id`, `camera_pose`, `solution_plan`,
`last_actions[].execution`, `event_name` and `game_time_seconds`. YAML uses
`geometry_3d`, `layout_3d`, `solution_plan` and `solution_language`. Perception
enables stable object IDs; there is no independent track identity toggle.
Image calibration and coordinate conventions are fixed interface instructions.

Events and observations use cumulative `game_time_seconds` across lives. Public
events omit per-life time. `remaining_seconds` follows the configured budget
clock; `remaining_interactions` is `max(0, max_interactions - interaction_count)`
when the observation is prepared. Legacy model-call-budget snapshots keep their
original semantics. Historical archives retain their recorded protocol versions.

## Observation

The environment supplies current RGB, enabled structured annotations, previous-round
action records and global anonymous allowlisted event deltas. The default harness
adds its metadata band and notebook; see [default harness](default_agent_harness.md).
The public interface excludes the supervisor's box overlay, raw console, scoring predicates, milestone flags,
raw targetnames/entity indices, private identity registry or arbitrary engine state.
Current paper tracks use 852×480 RGB, matching the profile-controlled native capture.
The baseline harness keeps the current frame at this resolution and sends historical
memory frames at half width and height (426×240). The default notebook holds 4096
characters and up to five memory images, for at most six attachments including current.
Resizing belongs to the harness and leaves environment observations unchanged.
Historical entries in input `images` include the model-authored `note` when supplied
and the capture-time `camera_pose` when it was exposed in public proprioception.
The harness snapshots this pose automatically; the model only returns frame references
and optional notes in memory updates. Historical poses use the existing world eye
position and forward/left/up axes, and never replace the current pose. Segmentation/box-rendered
images remain supervisor-only; enabled perception still supplies structured JSON.

| Field | Meaning |
| --- | --- |
| `perception.proprioception.camera_pose` | Compact `T_c2w`: world eye position and three world unit axis vectors `forward`, `left`, `up`; one public pose authority. |
| `perception.proprioception.player_velocity` | Instantaneous **body** linear velocity in Source world coordinates, Source units/second; no finite difference between images. |
| Fixed image calibration | Image dimensions and horizontal/vertical FOV in the system instructions, derived from the run configuration and frozen capture profile. |
| `perception.exteroception` | Current visible `objects`; coordinate and annotation conventions are fixed instructions. |
| `objects[]` | obj_frame_id, semantic_class, normalized bbox_2d, world bbox_3d and stable obj_global_id when enabled. |
| `layout_3d` | Separate top-level dynamic world-coordinate object mapping, B/C/C-Ego only. |
| `solution_plan` | Fixed grounded authored solution, C/C-Ego only; not a live progress update. |
| `event_feedback` | Global anonymous event deltas, independent of visibility, Layout, plan and stable IDs. |
| `action_feedback.last_actions` | Every requested action in the previous execution round, with gated execution outcomes and actual execution start/end times. |
| `action_feedback.pose_trace` | Shared previous-round self-pose samples; requires execution feedback and 3-D perception. |

`geometry_3d` controls camera pose, visible OBB and body velocity disclosure;
`perception` controls the base semantic channel. All four paper suites enable
both, plus stable IDs and event/execution feedback.
The underlying configuration still permits reduced channels for other uses.

### Geometry, units and visibility

Visible `bbox_3d` is `{center: [x,y,z], half_axes: [a,b,c]}` in **Source world
coordinates**, the same frame as Layout, camera position and body velocity.
World +Z is vertically up; gravity acts along world -Z. X/Y span the horizontal
plane and are map-fixed axes, not the player's current forward/right directions.
Corners are `center +/- a +/- b +/- c`; `a,b,c` are three world-space half-edge
vectors, not scalar dimensions, and side lengths are twice their norms.
World coordinates do not broaden visibility: Main still supplies only currently
detected visible objects and never fills its object list from the private registry
or Layout. Unseen geometry is disclosed only in the Layout assistance conditions.

Head/camera axes follow Source's **x forward, y left, z up (FLU)** convention.
They rotate with the current view, including pitch, so head +Z need not align
with world +Z. Image coordinates are separate: image x goes right and y goes down.
`camera_pose` stores `position`, `forward`, `left`, `up`, a compact representation
of **T_c2w**, not T_w2c. Each axis is explicitly supplied in world coordinates:
`forward` is head +X, `left` is head +Y, and `up` is head +Z. For example, a
level camera aligned with world +X at `[10,20,64]` receives:

```json
{"position": [10,20,64], "forward": [1,0,0], "left": [0,1,0], "up": [0,0,1]}
```

For column vectors, the equivalent transform is:

```text
R_c2w = [forward | left | up]       # basis vectors are columns
T_c2w = [[R_c2w, position], [0, 0, 0, 1]]
p_world = position + R_c2w @ p_camera
v_world = R_c2w @ v_camera          # directions/velocity receive no translation
```

No rotation matrix or duplicate 4x4 matrix is sent. The public boundary derives
`left = up cross forward` from the snapshot's existing forward/up vectors;
the agent receives all three axes and need not calculate a cross product.
This avoids relying on the misleading native Portal 2 `GetLeftVector()` name.
Visible boxes and velocity already use world
coordinates, so agents need not perform this conversion or calculate projection
matrices to use the provided 2D targets. The internal projection helper uses
right/up/forward intermediates; this does not change the public FLU pose convention.
Position/box/velocity values round to 0.001; unit forward/left/up directions to
0.000001. FOV corresponds to the delivered image aspect ratio, with
`vfov = 2*atan(tan(hfov/2)/(width/height))`. Pose, body velocity and object geometry
come from one paused segmentation snapshot, aligned with the RGB observation.
Missing new VScript velocity telemetry fails explicitly rather than inventing zero.

Visibility uses at most eight deterministic OBB surface samples in the default
query. **Any tested sample with clear line of sight admits the full bounding
box, including occluded portions.** This does not guarantee detection of every
exposed real pixel. Current FOV, profile distance, entrance seen gate and physical
state gates also apply. bbox_2d is a clipped projection of the full 3D box,
rounded to three decimals, not a visible-region mask or a separate detector.
Neither the box center nor its envelope guarantees reachability or portal compatibility.

Objects visible only through a portal produce no current visible detection or
actionable `obj_frame_id`. They may still have an `obj_global_id` in Layout,
the plan or memory; that identity does not establish current visibility.

`supervisor.bbox_render_mode: 2d|3d` changes supervisor visualization only.
The 3D supervisor/log sidecar may contain `bbox_3d_segments`; model adapters
strip render-only segments and keep bbox_2d and bbox_3d. No second annotated
image is sent to the model.

Normal flat-ground speed is calibrated at 175 unit/s in the profile; acceleration,
braking, jumping, gels, funnels and other forces alter instantaneous motion.
In protocol v107/profile v18, ordinary image-point navigation waits for actual
arrival and low horizontal speed; intermediate grounded stages may finish
with nonzero velocity. Ordinary doors use a target behind the door, while
`pre_entrance_door` uses bounded forward input across its coordinate change.
Every crossing attempt ends the round for a fresh observation. Controller
details are in [control execution](control_execution.md#shared-feedback-control-and-placement).
No unverified 600-unit gravity constant is published as measured physics.

### Portal annotations

Portal existence and pair connectivity are separate judgments. The public
`semantic_class` combines them only when sufficiently confirmed:

| Annotation | Meaning |
| --- | --- |
| `active_blue_portal` / `active_orange_portal` | Confirmed present and linked in the latest portal sample. |
| `inactive_blue_portal` / `inactive_orange_portal` | Confirmed present but unlinked; losing the partner does not mean this portal disappeared. |
| `uncertain_portal` | Color, presence or connectivity is unconfirmed; this label establishes neither a usable passage nor confirmed absence. |
| No entry after confirmed absence | The candidate is filtered from visible objects and Layout, even if its engine entity remains. |

Absence from visible objects alone can also result from occlusion, FOV or other
visibility gates. An inactive portal is an existing unlinked portal, not a hidden
residual entity. Unknown candidates remain generic `uncertain_portal` objects subject to
the normal channel and visibility rules.

Portal status uses a recent sample taken while simulation advances before
capture; it is not guaranteed to describe exactly the same tick as paused RGB
and geometry. A supporting surface can change during sampling. Unconfirmed
results are not converted into absence or a working pair. Late attachment to
an unlinked candidate without earlier placement or linking evidence may leave
its presence unknown. Use current images and feedback when state changes.

`presence`, `linked`, `lifecycle`, `detector_touch` and the raw snapshot are internal
bookkeeping, not additional agent observation fields. Implementation rules and
engine tests are documented in [portal state](observation_and_action_protocol.md#portal-annotations).

### Dynamic Layout and Solution Assistance

`layout_3d: true` requires perception and effective stable IDs. Public
`layout_3d` has `objects` mapping obj_global_id to
`{semantic_class, bbox_3d}`. It has no duplicate camera_pose. It is refreshed on
every observation and includes behind-camera, occluded and offscreen objects.
Moving boxes update; physical `active_when` gates can remove or replace entries.
Membership also depends on scene annotations, identity resolution and channel
filtering. Absence alone does not establish a device's activation state.
It reduces exploration, spatial integration, layout memory
and offscreen geometry tracking. It contains no causal graph, complete state,
wall mesh, reachability graph or solver. Main already supplies visible boxes in
world coordinates, so B-A does not measure removal of local-to-world conversion.
Dynamic geometry/presence can itself
reveal some state, so it is not described as a static map.

`solution_plan: true` requires Layout. `solution_language: zh|en` selects exactly `plan` or
`plan_english`; missing selected text is an error, with no fallback. Every
`{alias}` is followed by `(obj_global_id)` of the same Layout object. Text stays
fixed throughout the run. Checkpoint volumes and solution-specific geometry
are disclosed only with plan (C/C-Ego), including in the visible-object channel.
A checkpoint annotation is not evidence that its milestone has been reached.

Some gel/shootable-plane and angled-panel gates use authored progress predicates
as proxies for physical operability or geometry when the engine cannot expose
the exact surface state. Preserve their physical meaning; do not add objects
merely as route hints. Such proxies require actual game validation. Offline
`analysis` and `static_graph` map metadata are never included in model input.

### Global anonymous events

A/B/C/C-Ego all receive the same event policy: allowlisted event deltas can
originate from unseen, occluded or offscreen objects. There is no seen or
visibility gate, and event anonymity does not depend on stable_object_ids,
perception, Layout or plan. Visible objects, Layout and solution mentions
retain their stable IDs; events never acquire those IDs or substitute pseudonyms.

Public object event fields are `event_type`, `game_time_seconds`, `device`,
`event_name`, and `portal_color` where applicable. `device` is the existing
curated device family, not a per-instance label or the perception semantic_class;
`event_name` retains the existing canonical event name. No obj_global_id,
grounding_status, classname/semantic_class enrichment, targetname, entity index,
instance UID, location, box or causal relation is exposed. Player/self events
and player_death remain available. Engine seen telemetry, scoring predicates,
progress, derived benchmark triggers and checkpoint-completion telemetry remain
private. Unknown event types/fields are dropped by the existing allowlist.

For portals, `OnDisappeared` with `portal_color` reports confirmed absence at
the event's time, including surface invalidation or fizzler clearing.
`OnFizzleAllPortals` reports a fizzler clearing both colors. A later placement
can restore a portal before the current observation, so these events do not
establish its current state.

The existing VScript output selection, tracking and duplicate-suppression rules
remain unchanged, including suppression of noisy turret state outputs and
duplicate turret deaths. Preserve event order and timestamps. Do not merge equal
anonymous records: distinct devices can emit identical events. The channel is a
delta, not a state snapshot or a replay of history on first sighting; missing
events do not establish that no physical state changed. Private raw telemetry
and scoring records retain their original identities and relations.

Global events can reveal an unseen device family's existence; timing or a unique
family can permit instance inference. Main therefore includes limited global
event cues, not RGB-only sensing. B/C may associate the same anonymous cues more
easily using Layout/solution; that is part of the assistance effect. Different
trajectories can produce different event sequences under the same policy.

## Identity and actions

Stable object IDs use eight lowercase hexadecimal characters with no prefix:
`SHA-256(JSON([map_id, targetname, entity_index, prop_class]))[:8]`.
All engine entities include their index, so same-named entities remain distinct.
Missing names and synthetic geometry's absent engine indexes are encoded as
`null`. JSON uses ASCII escaping and compact separators. Neither first-seen
order, `life_id`, nor runtime instance UID participates.
A replacement spawn with a changed index gets a new ID, including cubes and
turrets. Fixed solution-plan references do not automatically rebind to replacements.
An ID does not guarantee unchanged state or distinguish engine-index reuse.
Duplicate identities in visible objects or Layout are rejected, never silently
merged. A per-map bidirectional cache computes each ID once and checks truncated
hash collisions, which fail explicitly rather than aliasing different objects.

Object actions accept `obj_frame_id`, a positive integer identifying a visible
object in the current decision observation. `obj_global_id` is an association
field, not an action selector. Resolve a Layout/plan global ID to the current
visible object's frame ID before choosing an object action. Historical IDs are
not valid selectors for the current frame.

All object labels and image coordinates in an action list resolve before the
first action executes. Object labels bind to concrete entities, whose current
geometry may then be followed by the controller. Image coordinates freeze a
world-space surface hit in the original decision view: moving first and aiming
second still aims at that original hit, not at the same pixel in the view after
moving. End the list and obtain a fresh observation to target the new view.
The runner binds decisions to `frame_ref` and rejects stale execution; the
manual HTTP endpoint requires the same binding.

Action submissions use `ActionBatch`; the default model response envelope is defined
in [default harness](default_agent_harness.md#model-response-envelope). The current track
bounds each list through `agent_output.max_actions_per_decision`. Returning no valid
action still consumes an interaction. `move_to_image_point` accepts only `image_xy`.

Action parameters come from one JSON Schema source used by prompts, validation,
and manual controls. Unknown fields, strings in numeric fields, booleans as
numbers, NaN/Infinity, malformed vectors, invalid enums, and out-of-range image
coordinates are rejected before execution. Turns are limited to 0..179 degrees;
larger rotations must be split into decisions. Distances use Source units;
`tolerance` defaults to 48, search radius to 1024, navigation timeout to 10 seconds.
Input sequences additionally enforce their existing total-duration limit.

Python-only nearest-object helpers query engine geometry and may select off-screen
targets; they are absent from the agent catalog. The retained public
`traverse_portal(portal_color)` is a documented exception: it selects by color
and internally accesses the paired portal geometry, without a current-frame
portal obj_global_id. Controllers use poses/raycasts
internally. Python world-space helpers use Source coordinates (Z up); perception supplies an explicit coordinate source
through world-frame `bbox_3d` and compact camera-to-world `camera_pose`, while RGB and 2D boxes alone do not. Remembered
coordinates may be stale, and box centers need not be reachable navigation or
valid portal targets. Report control modes separately. Fix resolution,
FOV, game speed, and subtitles/audio-caption settings across comparisons; this
change does not alter the user's live game settings.

## Feedback and budgets

With execution feedback enabled, executed actions carry
`execution.timing` with `life_id`, `start_game_time_seconds`,
and `end_game_time_seconds`. Duration is derived by subtraction, not transmitted.
Rejected/skipped actions have
no execution interval; unavailable boundaries are omitted.
Top-level `action_feedback` groups `last_actions` and the optional `pose_trace`;
the same JSON is saved as `action_result.action_feedback` and displayed in the
supervisor's action reply, outside the State block.
With 3-D perception also enabled, `action_feedback.pose_trace` contains only the
preceding action list's samples (`life_id`, `game_time_seconds`, `camera_pose`).
Sampling uses the existing engine tick at approximately 1 Hz during execution,
plus each action's start/end, with identical time-and-pose duplicates removed.
There is no eight-point cap, interpolation, intermediate RGB, object perception,
or additional sampling pause. Samples use the existing Source-world camera pose
conventions and actual engine timestamps. Failed reads remain gaps. Death closes
the old trace before reload; samples never bridge lives. The trace ends at action
execution, before observation preparation, and is not replayed in later rounds.
Crossing `pre_entrance_door` can cause a normal pose discontinuity; portal travel
and other teleportation mechanics can also produce discontinuities within a life.

Execution feedback is the `execution` block of each `action_feedback.last_actions`
entry: a four-state `status` (`rejected`, `error`, `completed`, `skipped`)
plus `detail`, the interface's own reason text. `rejected` covers interface
refusals before
any execution (unparseable decision, invalid action, exhausted budget,
already completed task — the detail prefix names which); `error` means the
controller or input sequence started and failed; `skipped` means the item
was requested but never ran because an earlier item stopped the round;
`completed` means the
controller finished delivering its planned inputs (mouse moves, keys,
waits), never that the action achieved its purpose — a fired shot can
miss or land on a portal-incompatible surface, a use input can fail to
grab or press, a traversal can fall short. `detail` narrates what was
sent or closed-loop verified and phrases unverified effects as attempts
("attempted to fire blue portal"); effects are judged from
`event_feedback`, perception, and the images, never from status or
detail. The whole block is gated by
`execution_feedback` (default on); with it off, `action_feedback.last_actions` still names
every requested action but not its outcome.

Raw controller results, including `final_distance` and segment counts, are
retained in `action_result.result` for debugging, outside model inputs.
Their distances are controller-specific Source-unit measurements, not a
universal task-progress score. The normalized execution outcome is
recorded inside `action_result.action_feedback.last_actions[].execution`, together
with all skipped items and the optional shared `pose_trace` in `action_feedback`.

Game time remains authoritative for task metrics. `count_agent_time` retains its
existing budget meaning. `max_decisions` defaults to 1000 and bounds malformed or
zero-progress loops even when game time is paused; exhaustion is `decision_limit`,
not task completion. Summaries distinguish method invocation time, measured
model API time, supervised review time, manual action count, and autonomy.


Baseline memory update recovery: a nonempty image selection with no valid entries
preserves previous available images; an explicit empty list (or null) clears them.
A partially valid selection replaces the previous list with valid entries, in order;
only the first five survive the default budget. Omitted notes preserve captions for
retained frames; empty or null notes clear them. Notes are capped at 160 characters.
Copied camera_pose fields are ignored; capture-time snapshots remain authoritative.
The harness supplies memory_update_feedback on the next decision only when the
previous update was rejected or repaired, including text/note truncation and dropped
references. Committed repair statistics exclude rejected updates.
