# Control interfaces

Egocentric basic control expresses body-relative inputs, posture, and view
changes. Grounded control adds skills that use scene targets to approach,
align, interact, or traverse. The base view controller is calibrated:
`aim_at_image_point(image_xy)` is grounded: it ray-casts a scene surface in the decision frame and tracks that fixed world hit; no hit fails;
this is not raw keyboard/mouse control. Both conditions share held-object
precondition checks and the same observations and budget rules.

The default catalog has 13 egocentric actions. Setting
`agent_output.grounded_control: true` adds 14 grounded skills (27 total).
`aim_at_image_point`, `move_to_image_point` and `aim_at_entity` require grounded control. `pick_up` attempts one E
tap in place; `approach_and_pick_up(obj_frame_id)` approaches a cube or turret,
aims, attempts pickup, and levels pitch. `press_button` and `pick_up` require empty
hands; `drop` requires a held object. Effects are checked in later observations.

Use the `solution_ego` track for the control ablation and
`agent_output.grounded_control` to select the permitted catalog. Agent object
actions use `obj_frame_id`; the Python-only `bbox_label` and `EntityRef` selectors
remain separate. The current catalog and validation schema are authoritative;
retired action names are rejected. Historical archives retain their saved protocol.

`crouch` persists until `uncrouch` or input cleanup. `level_view` resets only
pitch, preserving yaw. `press_button` and `pick_up` act in place;
`approach_and_press_button` and `approach_and_pick_up` also move and aim.
Python-only `aim_at(world_point)` and `move_to(world_point, ...)` remain
world-space controller capabilities; agents submit their image-point counterparts.
The grounded `traverse_door` skill attempts to cross the selected door.
Door-ray hits use the same backend, including passed-door rejection.
Every crossing attempt ends the round for fresh observation.

## Ownership

| Package | Responsibility |
| --- | --- |
| `control/actions/` | Action values, validation, schema, catalogs, frame resolution and execution |
| `control/controller/game.py` | `GameController`: shared input state and core game capabilities |
| `control/controller/{view,movement,interaction,world_queries}.py` | Core capability implementations |
| `control/perception/` | Engine protocol, queries, frame-label resolution, projection and drawing |
| `control/timed_input/` | Input sequence values, limits, validation and `TimedInputExecutor` |
| `control/grounded_control/` | Explicit `GroundedController`, composite implementations and their catalog |
| `control/common/` | Shared value types and pure geometry |
| `env/benchmark/actions.py` | Environment action batches, submission schema and action-list limits |
| `harnesses/pbench_baseline_harness/actions.py` | Default harness model response envelope |
| `env/input.py` | Shared keyboard and mouse event interface |
| `env/window.py` | Window activation, dimensions and capture |

`GameController` does not load or attach extended methods. It owns one
`input_controller`, one `console`, and one `perception` query service.
View and movement feedback controllers and the timed executor share the
same input backend; closed-loop skills are not compiled into timed sequences.

`ActionSpec` describes an action contract. Catalog membership is explicit;
adding a controller helper does not automatically expose it to agents.
`actions/schema.py` contains shared metadata and JSON Schema construction,
`catalog.py` selects the egocentric actions, `models.py` validates requests,
`resolution.py` freezes frame-relative targets, and `execution.py` dispatches
validated requests through `egocentric.py` or grounded skills.

## Core API

```python
from pbench.control import Action, ActionExecutor

controller = runtime.create_game_controller(ensure_vscript=False)
executor = ActionExecutor(controller)
action = Action("turn", {"direction": "left", "degrees": 15})
action.validate()

# The caller owns pause/resume, observation and lifecycle cleanup.
controller.release_inputs()
try:
    runtime.resume()
    result = executor.execute(action, remaining_seconds=2.0)
finally:
    try:
        controller.release_inputs()
    finally:
        runtime.setpause()
```

The bootstrap opt-out above assumes the environment has already initialized
the map's VScript API. By default, creating a controller initializes it.

A benchmark decision uses the configured `agent_output.max_actions_per_decision`
limit. Before execution,
`resolve_round(actions, controller)` resolves every image point and visible `obj_frame_id`
while the game is paused on the decision frame. Later actions use these resolved
targets even if an earlier action changes the view. The first resolution failure
rejects that action and skips all following actions.

`controller.perception` owns the latest complete snapshot and geometry cache.
`latest_snapshot` returns a detached copy; `metrics` returns query diagnostics.
`controller.resolve_bbox_label(label)` resolves the label against the internally
retained snapshot. A bbox label is local to its observation; `EntityRef` identifies
an engine entity. Engine entity indexes are only meaningful within their map.

The catalog's `move_to_image_point` selects a surface hit, turns in place toward
it, then walks straight toward it without path planning. Grounded movement and
interaction share the view and settling behavior described below. Door crossings
end the round for fresh observation.
`press_button`, `pick_up` and
`drop` each send one use-key tap; their success means the input was attempted,
not that the game outcome was verified.

## Timed Input

### Shared execution budget

Every benchmark action activates one `ExecutionContext` with an absolute
monotonic deadline and a lifecycle cancellation callback. A `ContextVar` scopes
it to the synchronous action call; core and grounded composite stages inherit
the same context without forwarding separate budget parameters. The context
is restored on exit, including failures. Do not move a stage into a new thread
without explicitly propagating its context.

Control-side waits, console queries, input presses, and feedback correction
ticks check this context. Waits poll at most every 20 ms, query timeouts are
clipped to the remaining budget, and late query responses are discarded.
Existing local movement/view timeouts remain additional limits; they cannot
extend the action deadline. Expiry or cancellation stops subsequent composite
phases, including final view restoration, while input-release `finally` blocks
still run. The outer environment pauses and recovers lifecycle state afterward.
This is cooperative cancellation: OS scheduling and in-flight backend calls
can delay detection; it is not a hard real-time guarantee.

`remaining_seconds` is converted at the `ActionExecutor` entry boundary.
Standalone `TimedInputExecutor.execute` accepts its existing budget/cancellation
arguments and converts them to the same context policy; benchmark dispatch
does not pass a second budget into it. The 15-second declared timed-input
allowance and the experiment budget retain their existing meanings.
Direct Python controller calls are unscoped by default. Callers can explicitly
use `with ExecutionContext(deadline=..., should_abort=...).activate():` from
`pbench.control` to bound an entire composite or several synchronous calls.

```python
from pbench.control import InputSequence

timed_input = runtime.create_timed_input_executor()
sequence = InputSequence.from_value({
    "segments": [
        {"seconds": 0.5, "keys": ["w"]},
        {"seconds": 0.3, "keys": ["w"], "mouse_delta": [80, 0]},
        {"seconds": 0.1, "buttons": ["left"]},
        {"seconds": 0.5},
    ],
})
# Run inside the same resume / try / release / pause lifecycle as above.
result = timed_input.execute(sequence, remaining_seconds=2.0)
```

The authoritative sequence limits and validation live in
`timed_input/sequence.py`. Keys and buttons describe the complete held state
for each segment; omitted inputs mean empty. Shared inputs remain held across
adjacent segments. Mouse delta is sent once at segment start. Input-free segments
wait. There is no interpolation or scripting engine.

The executor validates before playback, uses cumulative monotonic deadlines,
checks cancellation during segments and releases inputs on exit. Excessive
dispatch delay aborts playback rather than compressing later presses. Results
include requested and elapsed duration, completed segments and an abort reason.

The agent's `move_for_duration` action uses this executor. Declared `move_for_duration` and `wait` seconds
count toward the 15-second round allowance; this is not a declaration of the
duration of navigation or other feedback actions. The experiment also applies
its remaining execution budget. Seconds are wall time at normal game speed,
not exact simulation ticks. Direct `wait` calls retain any already-held input.

## Grounded skills

```python
from pbench.control.grounded_control import GroundedController

grounded = GroundedController(controller)
# Requires a successful perception query containing this label.
result = grounded.approach_and_pick_up(bbox_label=1)
```

Extensions reuse the core controller's input state, queries and method overrides.
Composite helper overrides on a `GroundedController` subclass remain local to
that extension. Manual/replay `ActionExecutor` calls can dispatch grounded skills; agent
`ActionBatch` validation admits them only with `allow_grounded=True`.

The optional package is loaded only when explicitly requested. An absent package
does not prevent core use. Import failures inside an installed extension are
reported instead of being silently treated as an absent package.

## Current API

The packages above are the supported import paths. Deprecated modules,
controller names, runtime factories and perception aliases have been removed.
Use `GameController`, `TimedInputExecutor` and `EntityRef`, with an explicit
`GroundedController` for composite skills. Python navigation helpers accept `timeout_s`; submitted `move_to_image_point` actions
accept only `image_xy`, with the controller owning timeout and tolerance.

The benchmark uses the unified egocentric/grounded catalog. The flat
`ControlConfig` contains core and grounded skill parameters.

## Shared feedback control and placement

View actions share a feedback controller with action-specific alignment
tolerances. Relative `turn` favors quick approximate alignment; world-point
aiming adapts to target distance and player motion. Leveling and other
absolute-angle actions use their configured tolerances. There is no public
precision flag, and successful alignment does not guarantee portal placement.

Ordinary `move_to_image_point` turns in place toward the target, then walks
straight toward it and waits for arrival and settling. It has no path planning,
obstacle avoidance or hazard detection. Some composite stages return while still
moving so momentum can carry into the next stage. Python `move_to` and
`align_pose` expose this distinction through `stop_on_arrival`.
Movement stops on timeout or sustained lack of progress. Failed approaches
stop the composite.

View alignment completes when the controlled axes satisfy the action's
tolerances, and stops on timeout or insufficient progress.
`turn` fixes the selected absolute angle at execution time;
`level_view` and `look_up/down` control pitch only, independently of translation.

The controller samples the current pose and applies bounded mouse corrections,
using finer feedback near the target. Each axis stops correcting independently
once aligned. This loop is shared by `aim_at_entity`, world-point aiming,
and absolute-angle actions. `aim_at_entity`
queries the entity center once at execution, rather than following its motion.

Grounded `aim_at_image_point(image_xy)` and `fire_portal_at` resolve a real
scene hit once on the paused decision frame, then track that fixed world point
from the live eye position. No world-coordinate argument is exposed. No hit
rejects resolution; firing requires successful alignment. The engine scene
trace excludes synthetic movement-only blockers and does not recursively trace
through portals. A hit does not certify portal compatibility, and moving surfaces
are not followed after resolution. Egocentric-only runs use `turn` and
`fire_portal` instead.

Pickup and pedestal pressing approach within interaction range; floor-button
approach and stair climbing move onto their selected targets. Ordinary
image-point navigation and these skills level pitch before moving and after
successful completion. Pickup, pedestal pressing, floor-button approach and
stair landing require settling; intermediate composite stages may preserve
motion. Moving targets can be missed.

Cube placement adjusts the held cube toward the selected button and attempts
to release it. Confirming release does not establish button activation.

Fire, E/use and jump send one brief input pulse, then release it. Inputs are
released even when interrupted. These actions do not retry or verify the
resulting game effect. Exact timing and distance defaults belong to the
control profile; see the [configuration reference](../../pbench/configs/README.md).

## Agent-facing protocol

Agent observations, coordinates, visible-ID target permissions, feedback and
portal-color traversal exceptions are defined in the [Agent Protocol](observation_and_action_protocol.md).
Raw Python/debug selectors are separate from the agent-facing schema.
Experimental conditions and the scope of the control ablation are defined in
[experiment design](../usage.md#evaluation-tracks).
