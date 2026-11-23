# Model requests and diagnostics

The shared client in `pbench/harnesses/common/model_client.py` uses the OpenAI
Python client's compatible Chat Completions interface. Stream processing lives
in `model_stream.py`; the baseline parses completed outputs in
`pbench/harnesses/pbench_baseline_harness/decision.py`.

## Endpoint and credentials

Bundled remote presets use `https://openrouter.ai/api/v1`. Set `OPENAI_API_KEY`
for that endpoint. A local `.env` can supply the variable; keep it ignored by Git.
Custom compatible endpoints are configured with `agent_model.base_url` and
`agent_model.name`. Model IDs and provider availability must be checked against
the service you actually use. The preset directory does not provide model weights.

The API key is not stored in frozen configuration, manifests, or reports. An
explicit model `proxy_url` configures a proxy; omission does not inherit machine
proxy environment variables. Avoid embedding credentials in proxy URLs.

## Request settings

- `response_format` selects JSON-object or strict JSON-schema mode. The harness
  supplies the schema for the permitted action set; local validation always runs.
- JSON text must be a single valid envelope. Markdown wrappers and invalid
  action parameters are not repaired into executable actions.
- `reasoning_effort` maps to OpenRouter's reasoning settings on that endpoint;
  other compatible endpoints use their supported API fields.
- Null sampling parameters are omitted and use provider defaults. Null does not
  mean zero temperature or unlimited output.
- `top_p`, `top_k`, and `presence_penalty` are optional and endpoint-dependent.
  `top_k` is sent through OpenRouter's extra body.
- Example presets set a 131072-token output cap. Provider accounting may include
  both reasoning and visible output; notebook capacity is a separate constraint.
- Streaming output is assembled completely before parsing or executing actions.
  Heartbeats or reasoning activity do not count as valid decisions.

The resolved model settings and response metadata are recorded with each run.
Inspect actual returned model/provider IDs, usage, finish reason, and errors,
rather than assuming a requested provider route succeeded unchanged.

## Prompt cache

Optional `agent_model.prompt_cache` marks the fixed system prefix for supported
OpenRouter routes. It does not cache dynamic user observations or image memory.
The client accepts supported ephemeral cache settings and validates endpoint and
TTL compatibility. Omission adds no explicit marker and does not disable a
provider's automatic caching. Cache availability and billing are provider-specific.

## Response and action handling

The default baseline expects `observation`, `reasoning`, `actions`, and optional
`memory`. The explicit `avoid_reasoning_extraction` setting uses `notes` in place
of `reasoning` for endpoint compatibility. It changes model-visible messages and
schema, so keep the setting fixed within a comparison.

Actions pass the complete local schema and permission checks before execution.
Invalid memory updates receive feedback without bypassing action validation.
Recorded output text is a model response, not a claim about unrecorded internal
reasoning. See the [default harness](default_agent_harness.md).

A response ending with `finish_reason=length` consumes one model return and one
interaction, executes no actions or memory changes, and receives rejection
feedback on the next decision. It is not silently retried until a valid answer
appears. Reported usage and costs remain recorded.

## Errors, retries, and budgets

Transient network, rate-limit, and service failures use bounded transport retries
within the decision deadline. The default model examples allow seven retries
after the initial attempt, with randomized backoff and respect for `Retry-After`.
Exhausted service recovery terminates the run as a service error rather than
recording an ordinary unsolved chamber. Refusal handling has its own explicit
configuration and budget; it is separate from transport retries.

Malformed completed outputs count as model returns even when no action executes.
Differentiate API attempts, completed model returns, action-list submissions,
and actual game actions. Model request time is tracked separately from game time.
See the [environment protocol](environment_protocol.md).

## Inspect your own run

`decisions.jsonl` and related traces preserve model settings, observations,
returned text, committed memory updates, actions, feedback, and timing. Use the
[supervisor or trajectory explorer](../usage.md#interactive-testing) to inspect
them. Missing token or cost fields are unknown, not zero. Report usage coverage
alongside known totals; cached-token and reasoning-token details vary by provider.

Use `--dry-run` to validate batch settings without network access. A live batch's
provider preflight makes an actual request and can incur charges. Verify a single
map and your provider route before scaling concurrency.
