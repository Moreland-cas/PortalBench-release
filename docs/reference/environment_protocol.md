# Environment protocol

PortalBench defines interactive puzzle-solving tasks and an environment contract.
An agent can use any harness that respects the selected track's observation,
action, and evaluation rules. Model prompts, conversation history, notebooks,
planners, and internal tool loops are agent implementation choices.

For the paper's concrete agent implementation, see [default harness](default_agent_harness.md).

## Task specification and interaction

An independent map-run begins with a fixed task specification: the chamber goal,
known game mechanics, the selected observation/control interface, and budgets.
Shared mechanics text is published in [`task.py`](../../pbench/env/benchmark/task.py).
The initial goal is configured by `track.initial_prompt`. Message roles, prompt
templates, and whether this specification is repeated in model requests belong
to the harness. Every harness receives the same task specification for a track.

```text
task specification + initial observation
→ harness deliberation
→ submit action list
→ environment validates and executes the list
→ next observation + permitted execution/event feedback
→ repeat until completion or termination
```

An episode may contain several lives. Death does not create a new independent
trial or refund the run's time or interaction budget. The harness decides how
to manage its own memory across lives and must reset its state for a new run.

## Environment output

The environment-facing type is
[`AgentObservation`](../../pbench/env/benchmark/observation.py). The shared
[`observation boundary`](../../pbench/env/benchmark/boundary.py) projects engine data
into the public track interface before any harness receives it.

| Field/channel | Meaning |
| --- | --- |
| RGB image and `frame_ref` | Current delivered image, identified by `(life_id, env_step)` |
| `perception` | Track-enabled visible objects, public IDs, boxes, camera calibration and self state |
| `layout_3d` | Whole-scene object layout, only in tracks enabling this channel |
| `solution_plan` | Fixed authored solution, only in the designated assistance tracks |
| `last_actions` / `pose_trace` | Previous submission's permitted execution feedback and self-pose trace |
| `event_feedback` | Curated event deltas exposed by the selected track |
| `remaining_seconds` | Remaining time under the configured clock policy |
| `remaining_interactions` | Remaining action-list submissions before the current decision |

Exact geometry, visibility, event filtering and action semantics are specified
in [interface details](observation_and_action_protocol.md) and
[control reference](control_execution.md). The environment observation contains
no model-authored notebook, selected memory images, model messages or remaining
model-call counter. Evaluator-only telemetry and raw engine identities must not
be exposed through a harness's tools.

Perception, layout, assistance, image resolution and control flags belong to
**environment tracks**. Changing the harness does not change these permissions.
Different policies may choose different actions and consequently receive
different trajectories; the observation function and permissions remain fixed.

## Environment input

A submission is a nonempty, ordered `ActionBatch`, containing catalog-valid
`Action(name, arguments)` values. The environment contract does not require
natural-language reasoning or a memory update. The default harness's JSON
response envelope is documented separately.

The selected track defines the legal catalog and action-list length cap;
current tracks allow at most five actions per submission. Observation-frame
targets are resolved against the submission's current frame before execution.
Execution obeys the shared round duration cap and remaining game-time budget.
Failure, completion or an action requiring a new observation can stop a list;
unexecuted trailing actions are reported as skipped. A controller's successful
execution does not by itself certify the intended puzzle effect.

Implementation boundaries:

- [`actions.py`](../../pbench/env/benchmark/actions.py) owns the action-list type.
- `PortalBenchEnv.observe()` / `step()` provide engine observation and individual
  action primitives; the shared experiment runner owns the public observation
  projection, action-list execution and interaction accounting.
- Harnesses implement `observation → HarnessResult`; only `result.actions` is
  executed. Optional diagnostics are for logging, not environment commands.

## Budgets and termination

Current tracks use **300 seconds of accumulated game time and 300 interactions**:

```yaml
budget:
  game_time_seconds: 300
  max_interactions: 300
```

One interaction is one submitted action list, regardless of its action count.
A returned submission with no valid action also consumes one interaction;
validation failure does not provide a free retry. Initial observation delivery
does not consume an interaction. A failure that prevents the harness from
returning a submission is recorded as a harness/infrastructure failure, not a
successful task interaction.

Internal model calls, transport retries, planning, memory updates and tool use
do not consume environment interactions. The default clock pauses the game
during deliberation. Model calls, tokens, API latency, wall time and cost are
recorded separately; equal interaction budgets do not imply equal inference
compute. Operational timeouts must be reported and distinguished from the task
budget. Additional compute-matched tracks can impose an explicit resource policy.

Completion is checked after execution, before treating the last allowed
interaction as budget exhaustion. Otherwise the run ends on the first applicable
time/interaction limit or an explicit failure/stop. `interaction_limit` is a
normal budget termination. Existing `max_model_calls` snapshots retain their
original model-return budget semantics and are not relabeled as interaction runs.

Map execution stops independently on any of three conditions: the time limit,
the final progress milestone, or the declared exit door's `OnPlayerPass` output
(`OnPlayerPassed` is also accepted). An exit pass interrupts the current action
and skips the rest of its action list even when progress remains incomplete.
The exit is matched against the frozen map's `exit_door` targetname and, when
specified, entity index. Entrance doors and other door outputs do not complete
a task. `run_end.completion_reason` identifies `progress` or `exit_door`; budget
classification uses the first completion event's timestamp, with the configured
agent-time policy. An event beyond the deadline still stops execution and is
classified as `time_limit`.

New benchmark runs advertise `run.termination_protocol: 1`. In the game thread,
an exit pass samples the existing progress predicates once at the terminal
state, then emits an immutable `task_terminal` snapshot containing the progress
IDs, terminal time and effort. Normal final progress emits the same snapshot.
The gameplay clock and benchmark samplers freeze at that point. Python stops
the action and confirms that all preceding events have arrived through a
synchronous command barrier, with a **2-second wall-clock timeout**. No extra
simulation window or forced milestone completion is granted. Later raw events
remain diagnostics and cannot repair terminal progress or add deaths/effort.
If the asynchronous terminal event is missing, Python can recover it from the
game's immutable cached snapshot returned by that same command. Recovery checks
the protocol, map, completion reason, timestamp and settlement status, and records
`recovered_from: completion_snapshot`; it never manufactures progress events.
Manual inspection sessions do not enable this capability implicitly.

Offline evaluation checks each life containing an exit pass against that life's
complete progress prefix up to the terminal snapshot. An incomplete prefix logs
a warning (`exit_door_progress_mismatch`) and stores it under
`run.diagnostics.completion_warnings`, including when only selected metric
families were requested. Metrics and batch evaluation continue; an exit pass
credits the final checkpoint and its whole prefix at exit time, giving full
progress. Checkpoint jumps also log `progress_checkpoint_skipped`; runtime
events retain `skipped_progress_ids` so prefix backfill does not hide the jump.
The warning includes the run, map, life, exit time and missing milestone IDs.
Missing or inconsistent snapshots in the new protocol, or failed confirmation,
raise `TerminalSettlementError` (`terminal_settlement_failed`) separately.
Legacy sessions without this protocol retain whole-life consistency checks.

## Scoring and reproducibility

See [scoring and metrics](scoring_and_metrics.md) for completion, the best contiguous milestone
prefix across lives, pooled milestone-weighted progress and time curves.
Scoring uses authoritative environment records, independently of the harness's
beliefs, memory and claimed success. Private scoring predicates and milestone
flags are not agent inputs.

Freeze the track, harness, model, profile, map list, source identity and budget
semantics for each experiment. New interaction-budget runs require new snapshots;
historical records must retain their original interpretation.
