# PortalBench

PortalBench is a Portal 2 environment for testing embodied problem solving. It
provides 128 chamber specifications, game instrumentation, control APIs, a random
agent, a VLM baseline, run recording, and event-based scoring.

**Purchase [Portal 2 on Steam](https://store.steampowered.com/app/620/Portal_2/),
sign into Steam, and launch the game normally before testing.** This repository
does not include the game, game installers, Steam authentication replacements, or
a mechanism to bypass account/instance restrictions.

Original PortalBench contributions are for **non-commercial academic research
only** under the [license](LICENSE). Valve and third-party terms apply separately.

## 1. Install the Python environment

Use **Python 3.11**. The console transport currently requires `telnetlib`.

Download the [anonymous source ZIP](https://anonymous.4open.science/api/repo/PortalBench/zip)
and extract it. Open a terminal in the extracted directory containing
`pyproject.toml`. The commands below run from that directory; no access to an
author-owned GitHub account or repository is required.

Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
```

Linux:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
sudo apt update
xargs -a requirements/apt-linux.txt sudo apt install -y
```

The Linux desktop workflow requires an X11/Xorg session. These system packages
are listed separately from pip dependencies. See [installation](docs/installation.md)
for native 32-bit game libraries, display selection, and troubleshooting.

## 2. Download and deploy the 128 maps

The **`PortalBench-maps.zip`** archive is distributed separately from the source
code. It is not included in the anonymous source ZIP. An anonymous map-download
link has not yet been added to this code snapshot; live testing requires that
archive to be supplied through the accompanying anonymous materials. Do not
follow an author-owned repository or private Release link to obtain it.

Verify the [archive checksum](assets/maps/archive.json), then extract into
`assets/maps/`. The expected result is
`assets/maps/pbench_maps/<chamber-id>/<build-id>.bsp`.
See [map download and extraction](assets/maps/README.md).

Close Portal 2 before deploying the custom maps and VScript. On Windows, replacing
the example with your actual game installation path:

```powershell
python scripts/install_assets.py --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Portal 2" --dry-run
python scripts/install_assets.py --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Portal 2"
```

On Linux, set your actual native Steam library path:

```sh
export PORTAL2_DIR="$HOME/.local/share/Steam/steamapps/common/Portal 2"
python scripts/install_assets.py --game-dir "$PORTAL2_DIR" --dry-run
python scripts/install_assets.py --game-dir "$PORTAL2_DIR"
```

The installer checks BSP checksums and refuses differing existing files. Back up
custom VScript before explicitly using `--overwrite`. It does not replace game
binaries. The release has exactly 128 map YAMLs: Easy85 + Medium43. BSPs remain
outside Git and Git LFS.

## 3. Sign into Steam and open Portal 2

In Steam, open Portal 2's **Properties → General → Launch Options** and set:

```text
-windowed -w 852 -h 480 -netconport 2000
```

Sign in with an account entitled to the game and start Portal 2 through Steam.
Keep the game open, visible, and available to input while the test runs. On Linux,
use the native Linux game on the same X11 desktop as the Python terminal.

The examples below use `launch_game: false`: they attach to this existing game
instead of starting another instance. Linux defaults to display `:0`; see
[display configuration](docs/installation.md#linux) if your desktop differs.

## 4. Test the random agent — no API key required

Windows:

```powershell
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_windows.yaml
```

Linux:

```sh
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_linux.yaml
```

These short checks load one benchmark chamber, capture observations, execute
random actions, and save events/logs. They make **no model API calls** and require
no provider account or key. Each is limited to **30 seconds of game time or
three action-list interactions**, whichever is reached first; startup and host
overhead can add wall time. Random actions are not expected to solve the chamber.

A normal ending prints `RUN_BASELINE_RESULT` with a status, completion flag,
and `log_path`. A time/interaction limit with `completed: false` is a normal
unsolved test outcome. Setup, environment, and service errors are different.
Use the printed log's parent directory for inspection and scoring.

If you only need an offline check, with no game or map archive:

```sh
python -m pytest
python -m pbench.cli.run_suite --track main --harness pbench_baseline_harness --model random --difficulty easy --dry-run
```

Dry-run validates configuration and saves a batch plan; it does not verify
game connectivity, observations, or physical actions.

## 5. Run a VLM baseline

Keep the same authenticated Steam game running. Copy [.env.example](.env.example)
to a local `.env` and replace its placeholder with your API key, or set
`OPENAI_API_KEY` in the shell. The bundled remote presets use OpenRouter and
require an OpenRouter key. Never commit the real key.

Run automatically on Windows:

```powershell
python -m pbench.cli.run_baseline pbench/configs/examples/native_test_windows.yaml
```

Run automatically on Linux:

```sh
python -m pbench.cli.run_baseline pbench/configs/examples/native_test_linux_desktop.yaml
```

To inspect observations and confirm actions through a local browser interface,
use the supervisor instead:

```powershell
# Windows
python -m pbench.tools.supervise_baseline pbench/configs/examples/native_test_windows.yaml
```

```sh
# Linux
python -m pbench.tools.supervise_baseline pbench/configs/examples/native_test_linux_desktop.yaml
```

Open the printed localhost URL (default port 8768). Requested VLM decisions incur
provider charges. All model examples here attach to the existing game and use
the same observation/action protocol. Model presets live in
[`pbench/configs/models/`](pbench/configs/models/); service availability can change.
See [model configuration](docs/usage.md#model-configuration) for custom endpoints.

## 6. Score and replay a run

Replace `RUN_DIRECTORY` with the parent directory of the printed `log_path`:

```sh
python -m pbench.eval.evaluate_one "RUN_DIRECTORY" --html
python -m pbench.tools.supervise_baseline.replay "RUN_DIRECTORY"
```

The evaluator prints JSON and writes `evaluation.html`. Each default single-map
run creates its own subdirectory below `data/run_data/`; use the actual printed
path, not merely the output root. Logs and generated results are Git-ignored.

## Protocol, scoring, and advanced execution

Main supplies first-person RGB **plus local semantic/geometric annotations**,
camera pose, allowed events, and execution feedback. It is not RGB-only. Grounded
skills supplement egocentric primitives; `main_ego` disables those skills.
All 128 maps are evaluation tasks. Progress is the best continuous milestone
prefix within one life, pooled over milestone counts; completion is separate.

Parallel scheduling code is retained for appropriately provisioned environments.
It does not implement Steam login, supply anonymous/null identities, or bypass
Steam instance restrictions. The documented desktop workflow runs one game at a
time; retaining scheduling code does not guarantee multiple authenticated games
can run concurrently on one account.

- [Installation and troubleshooting](docs/installation.md)
- [Usage, models, and advanced execution](docs/usage.md)
- [Native game layout and inspection](docs/game_packaging.md)
- [Observation/action protocol](docs/reference/observation_and_action_protocol.md)
- [Python API](docs/reference/python_control_api.md)
- [Scoring](docs/reference/scoring_and_metrics.md)
- [All documentation](docs/README.md)

Automated tests and helper builds do not replace live Steam/game validation.
Supported configuration paths are documented; host/build-specific rendering,
controls, and account behavior still require a real single-map check.

## Acknowledgments and license

PortalBench uses and builds on [ppmod by PortalRunner](https://github.com/p2r3/ppmod)
and [PCapture-LIB by laVashik](https://github.com/LaVashikk/PCapture-LIB).
We thank their authors; original source headers and applicable upstream notices
are retained. Python dependencies retain their own terms.

Original contributions use the
[PortalBench Non-Commercial Academic Research License](LICENSE). Commercial and
profit-generating use require separate permission. This is a source-available
research license, not an OSI-approved open-source license.
See [third-party notices](THIRD_PARTY_NOTICES.md) for exclusions.
