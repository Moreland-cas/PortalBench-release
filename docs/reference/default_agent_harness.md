# Default agent harness

The paper compares VLM-driven agents under the shared
`pbench_baseline_harness`, within each environment track. This specifies the
agent implementation used for these experiments; PortalBench itself accepts
other memory, planning and tool strategies through the same
[environment protocol](environment_protocol.md).

## Input, state and output

The public harness interface is
[`Harness`](../../pbench/harnesses/base.py):

```python
def __call__(observation: AgentObservation) -> HarnessResult: ...
```

This callable signature is a PortalBench interface, not an LLM-wide standard.
The broader term *harness* describes the machinery around a model, such as
prompt assembly, memory, tools and the decision loop. Other systems may expose
that machinery through different APIs.

The input is the current public environment observation. Task and track
settings are supplied at construction. The harness owns any persistent state.
`HarnessResult.actions` is an `ActionBatch` or a rejected submission (`None`).
`error`, `events` and `metrics` are optional evaluator diagnostics. They are
never executed as environment actions. No notebook field is mandatory for a
different harness.

The default implementation constructs each model request from:

1. Task goal, game mechanics, track interface instructions and budgets.
2. The current observation and permitted execution/event feedback.
3. A bounded model-authored notebook and its selected past RGB frames.

Each decision starts an independent model request; full conversation history
is not automatically replayed. Cross-decision state is explicit in the notebook.
The internal `ModelObservation` adds memory to the environment observation and
is not an environment API type.

The model returns a JSON envelope containing `observation`, `reasoning`,
`actions`, and an optional `memory` update. The harness parses and validates it,
updates the notebook, and returns only the actions through the public contract.
Models can explicitly opt into `agent_model.anti_distillation: true` (default
`false`) to replace `reasoning` with `notes` in the prompt, examples, API schema
and local validation. `notes` is a short optional remark: return an empty string
or `null` when unused. It is logged but never executed or automatically carried
into memory or subsequent requests. The prompt asks for fewer than 300 characters;
this is not a hard action-validation constraint. This changes the frozen harness
condition and requires a new batch. See [model request compatibility](model_requests_and_diagnostics.md#response-and-action-handling).

The default `reasoning` field is model-generated explanation, not access to hidden
reasoning tokens. The normal policy uses one generation per decision;
transport retries can issue additional API attempts. Other harnesses may use
several generations to produce one action list.

## Model response envelope

The default harness expects the following JSON envelope. Diagnostic strings describe
the model's observations and explanation; only `actions` are executed.

```json
{
  "observation": "A button is visible behind the glass.",
  "reasoning": "Turn to inspect the route before approaching it.",
  "actions": [{"name": "turn", "arguments": {"direction": "right", "degrees": 20}}],
  "memory": {"text": "Button behind glass", "images": []}
}
```

`observation` and `reasoning` are required diagnostic strings. Decisions use the
`actions` list; the former single `action` envelope is unsupported. Missing or null `memory` preserves the notebook.
Memory validation is fail-soft: a malformed update retains prior state without
voiding otherwise legal actions. Empty or invalid action lists are rejected
submissions. Unknown action fields and retired names fail schema validation.

The model receives plain RGB with a metadata band occupying 40% of frame width
and 12% of height. The current frame uses the configured observation image size;
retained frames are resized to half that width and height for model input.
Current paper tracks send the current frame at 852×480 and retained frames at
426×240. Retained source snapshots are unchanged.
The default payload orders fixed `solution_plan`, dynamic `layout_3d`, carried
memory, current state and image references for cache reuse; layout is refreshed
each observation. Memory frames precede the current frame, with duplicates removed.

Prompt templates live in `pbench/harnesses/pbench_baseline_harness/prompts.py`,
with observation policy in `policy.py` and output parsing in `decision.py`.
Transport behavior is defined in [model requests](model_requests_and_diagnostics.md).

The composed system and user messages are recorded in each run. Internal
lifecycle and detector bookkeeping is not exposed to the agent.

## Multimodal notebook

Default configuration in
[`pbench_baseline_harness.yaml`](../../pbench/configs/harnesses/pbench_baseline_harness.yaml):

```yaml
agent:
  method: pbench_baseline_harness
memory:
  enabled: true
  max_chars: 4096
  max_images: 5
```

The notebook contains free text and a replacement list of RGB frame references.
For each decision, the only available images are the retained memory frames and
the current observation. The model selects at most `max_images` frames from this
set for the next decision. Removed frames cannot be recalled by their IDs.
Up to five retained frames accompany the current image (six images total); the current frame is
always last and duplicate attachments are removed.

The harness owns RGB array snapshots for retained frames, independently of the
run's logging files. After validation it releases every unselected snapshot;
there is no archive of all previously seen frames inside the harness.
`life_id` / `env_step` identify available frames, not a history lookup API.
Omitted or null `memory` preserves the notebook; omitted `text` or `images`
preserves that field. An empty image list clears image memory. Invalid updates
retain the previous notebook, while unavailable references and excess entries
are dropped and audited without invalidating an otherwise legal action.
Both text and image memory survive death and life-ID changes. A new independent
map-run starts with empty memory.

The notebook budget and update mechanism are fixed across compared models.
Their contents are model-authored and need not be identical. They are not
benchmark-wide requirements for future harnesses.

### Logging and inspection

The notebook remains visible in each run's `decisions.jsonl`. With memory
enabled, each default-harness decision emits a `memory_update` record containing
`memory.text`, `memory.images` (frame references and notes), and a `report` of
update validation, truncation and dropped references. This records the retained
notebook after validation; the model's proposed update is also in its logged
response. `ExpRunner` owns a `RunRecorder` that archives all observation RGB
files, perception sidecars and decision records for evaluation and replay.
This archive is not accessible through the harness memory interface. RGB files are archived under `rgb_images/` and referenced by
`life_id` / `env_step` in the image manifests.

`run_start.memory_budget` records the configured capacity;
`run_end.harness_metrics.memory` records aggregate memory statistics. Public
environment observations do not contain the notebook. The supervisor and replay
page show `memory_update` records in their history; referenced RGB frames remain
available in the archived observation history. See [single-map debugging](../usage.md#interactive-testing).

## Budget interpretation

The current environment budget is 300 game seconds and 300 submitted action
lists. Internal model calls do not consume interactions. A rejected default
model decision still consumes one interaction when submitted to the runner.
Model/API/token/latency/cost diagnostics are separate. Legacy configurations
with an explicit model-call budget continue to use that limit.

Comparisons should identify the VLM, inference settings, harness version and
environment track. Fixed interaction permissions do not make inference compute
equal. Results characterize VLM agents under this harness, rather than a
harness-independent ranking of intrinsic model ability.

## Code organization and another harness

`ExperimentConfig` derives environment-facing settings through
`pbench.experiments.run_config.build_agent_config`; harness-specific settings are
validated through the selected implementation's `configure_harness` hook. YAML
loading, programmatic construction and `dataclasses.replace` use the same path,
so prompts, standalone construction and recorded settings agree.

```text
pbench/
  env/benchmark/                 # environment observation/action types and projection
  control/                      # action catalogs and execution
  harnesses/
    base.py                     # common input/output contract
    registry.py                 # one factory per implementation directory
    common/                     # optional shared model transport, settings and tracing
    pbench_baseline_harness/     # default decisions, prompts, memory, context, random policy
    <another_harness>/agent.py   # another strategy and create_harness(config)
  experiments/                  # shared runner/config, composition, batches and evaluation
  io/                           # shared image/file serialization
```

`baseline` describes an experimental reference system; `harness` describes its
implementation. They need not be parallel abstractions in code. A baseline row
can be identified by `(track, harness, model, inference settings)`.

Shared transport and tracing have no notebook policy. Another harness may use
them or its own backend. Environment perception/control is shared through the
track, not reimplemented inside each harness. The generic runner persists
returned diagnostics without maintaining the default notebook.

To add a strategy, create `pbench/harnesses/<name>/agent.py` exporting
`create_harness(config)`, then a `configs/harnesses/<name>.yaml` selecting
`agent.method: <name>`. Return `HarnessResult` over the same environment
observation and `ActionBatch` types. Internal files and tools must only access
information permitted by the track. The historical `native` method name is
an alias for the default harness. Import implementations from their current
packages; the former `pbench.baselines` compatibility package has been removed.

## Interpretation for comparisons

> PortalBench specifies a harness-independent task and environment interaction
> contract, including observation permissions, legal actions, game-time and
> interaction budgets, termination, and scoring. In this paper, we compare
> different VLMs within each track using a shared agent harness with independent
> per-decision requests and a bounded multimodal notebook. Memory contents and
> trajectories are model-dependent; the memory mechanism and environment
> interface are held fixed.
