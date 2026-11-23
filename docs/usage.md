# Run and inspect evaluations

Follow [installation](installation.md): sign into Steam, deploy assets, and open
one native game on your desktop. The default examples attach to that process.

## Random agent without an API

```powershell
# Windows
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_windows.yaml
```

```sh
# Linux X11 desktop
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_linux.yaml
```

These presets use `model: random`, at most three interactions and 30 game-time
seconds. They need no key/provider and do not call a model service. They check
loading, observations, input execution, and recording; they are not solving
baselines or substitutes for a complete evaluation.

## Model configuration

Copy [.env.example](../.env.example) to an ignored `.env`, edit the key, or set
`OPENAI_API_KEY` in your shell. The bundled remote presets use OpenRouter and
require an OpenRouter key. Select a preset under `pbench/configs/models/`, or use
a local YAML with `agent_model.base_url`, `agent_model.name`, and the appropriate
response/sampling settings. Provider routing options must match your endpoint;
OpenRouter-specific fields are not portable to every compatible service.

A model example composes the track, harness, model, runtime, map and output path.
If you copy an example elsewhere, resolve its relative runtime/map paths against
the new YAML location. Never put real credentials in tracked files.

Automatic Windows run:

```powershell
python -m pbench.cli.run_baseline pbench/configs/examples/native_test_windows.yaml
```

Automatic Linux desktop run:

```sh
python -m pbench.cli.run_baseline pbench/configs/examples/native_test_linux_desktop.yaml
```

These make real provider calls and incur charges. The default model budget is
300 game-time seconds and 300 action-list interactions; model waiting time is
tracked separately from game time.

## Interactive testing

Use the same model configs with the local browser supervisor if you want to
inspect observations and confirm actions:

```powershell
python -m pbench.tools.supervise_baseline pbench/configs/examples/native_test_windows.yaml
```

```sh
python -m pbench.tools.supervise_baseline pbench/configs/examples/native_test_linux_desktop.yaml
```

Open the printed localhost URL (default 8768). A requested VLM decision still
uses your API. Human/manual execution through this tool is diagnostic activity
and should not be presented as an autonomous model evaluation.

The [Windows manual panel](installation.md#single-map-check) and
`python -m pbench.tools.low_level_control` support additional manual checks.
Use the documented random runner as the common automated entry for both OSes.

## Score and replay

The final `RUN_BASELINE_RESULT` line includes `status`, `completed`, and
`log_path`. Use the log's parent directory as `RUN_DIRECTORY`:

```sh
python -m pbench.eval.evaluate_one "RUN_DIRECTORY" --html
python -m pbench.tools.supervise_baseline.replay "RUN_DIRECTORY"
```

The evaluator prints JSON and `--html` writes `evaluation.html`. A normal
unsolved time/interaction limit differs from setup/environment/service errors.
Missing costs or token counts are unknown, not zero.

Single-map presets use unique run subdirectories below their configured
`data/run_data/` output root. Follow the printed path instead of assuming
the output root itself contains `events.json`. A custom `output_layout: direct`
requires a fresh directory to avoid replacing an existing run.

## Evaluation tracks

| Track | Additional information | Grounded skills |
| --- | --- | --- |
| `main` | Local public observations | Yes |
| `main_ego` | Local public observations | No |
| `layout` | Global object layout | Yes |
| `solution` | Layout and an authored solution | Yes |
| `solution_ego` | Layout and an authored solution | No |

Main contains semantic/geometric observations beyond RGB. Baseline memory holds
4096 text characters and at most five historical frames. The complete interface
and information boundaries are in the
[agent protocol](reference/observation_and_action_protocol.md).
Scoring is defined in [scoring and metrics](reference/scoring_and_metrics.md).

## Advanced batch execution

The scheduler and parallel runtime remain available for environments that can
legitimately launch the required game instances. They do not implement Steam
authentication or bypass instance limits. Multi-instance Steam use is not
established by retaining these source modules, nor guaranteed by this release.
Use the authenticated single-game workflow above as the initial supported path.

An offline batch dry-run needs neither a game nor an API:

```sh
python -m pbench.cli.run_suite --track main --harness pbench_baseline_harness --model random --difficulty easy --dry-run
```

All128, Easy85, and Medium43 are frozen released lists. `--appoint-map-number`
limits work scheduled in an invocation, not the complete batch scope.

For separately provisioned managed Linux workers, the existing
`pbench.cli.run_suite` and `pbench.cli.experiments` interfaces can create,
resume, inspect, and score batches. They are distinct from attaching to an
already-open desktop game. In particular, do not point `run_suite` at the
desktop runtime and assume its workers will reuse one authenticated game.

## Storage and portability

Single-map logs/frames are under the configured `data/run_data/` root.
Managed batch metadata/results use `results/<batch-id>/`; batch raw attempts
use `data/run_data/<batch-id>/`. These generated outputs are ignored by Git.

To rescore or replay elsewhere, preserve the run's events/logs/frames and the
matching release YAML. Annotation changes can change scores; use a fixed version.
A results summary alone does not contain the evidence needed to replay a run.

## Tests

`python -m pytest` runs offline checks; manual scenarios in `tests/manual/`
are excluded. They do not replace a live check on the target Steam game and OS.
The manual scenario browser remains available through
`python -m pbench.tools.live_tests --help`.
