# Evaluation configuration

Compose one track, harness, model, and machine runtime. Keep local settings in
your own YAML and credentials in `OPENAI_API_KEY`.

| Directory | Responsibility |
| --- | --- |
| `tracks/` | Observations, assistance, action permissions, and budgets |
| `harnesses/` | Baseline and notebook policy |
| `models/` | Endpoint, model ID, routing, reasoning, sampling, output limit |
| `runtime/` | Platform, game location, display, console, launch settings |
| `map_sets/` | All128 / Easy85 / Medium43 chamber lists |
| `examples/` | Single-map component configuration |

`benchmark_profile.yaml` fixes environment semantics and controller calibration.
Changing it changes the benchmark. Runtime settings are machine-specific.

Remote examples use OpenRouter. `OPENAI_API_KEY` must match the configured
endpoint; the variable name does not select a provider. The `random` policy
requires no key and is intended for pipeline checks, not chamber solving.
The low-level client's fallback endpoint is the public OpenAI API; composed
model presets explicitly select their own endpoint instead of that fallback.

Model presets do not distribute weights or grant model rights. Check provider
availability and terms. Preflight may make a charged API call; `--dry-run`
validates configuration offline.

See [usage](../../docs/usage.md) and [installation](../../docs/installation.md).
