# Install the test environment

The default workflow is the same on Windows and Linux: purchase Portal 2,
sign into Steam, deploy the custom maps/VScript, open the game through Steam,
then connect one Python test to the existing game. No authentication-replacement
component or game installer is provided.

## Requirements

- Python 3.11, with the checkout installed using `python -m pip install -e .`.
- An entitled Steam account and installed native Portal 2.
- The separate [128-map archive](../assets/maps/README.md) for live testing.
- A Windows desktop or native Linux X11/Xorg desktop with the game visible.

The source checkout alone is sufficient for offline tests and configuration
dry-runs. It does not include BSPs, game binaries, or model credentials.

## Deploy custom maps and VScript

Obtain the separate `PortalBench-maps.zip` through the anonymous materials supplied
with the submission, verify the [checksum](../assets/maps/archive.json), and
extract into `assets/maps/`. An anonymous download URL has not yet been added to
this code snapshot; the source ZIP alone does not supply the BSPs.

Close the game, then preview and apply the deployment using your real game path:

```powershell
python scripts/install_assets.py --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Portal 2" --dry-run
python scripts/install_assets.py --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Portal 2"
```

The same script works on Linux with its native Steam library path:

```sh
export PORTAL2_DIR="$HOME/.local/share/Steam/steamapps/common/Portal 2"
python scripts/install_assets.py --game-dir "$PORTAL2_DIR" --dry-run
python scripts/install_assets.py --game-dir "$PORTAL2_DIR"
```

The installer validates BSPs and refuses differing existing files. Back up any
existing `portal2/scripts/vscripts/mapspawn.nut` or customized benchmark files
before explicitly using `--overwrite`. It copies maps and instrumentation only.
Restart Portal 2 after VScript changes.

## Steam launch options

For both platforms, Steam → Portal 2 → Properties → General → Launch Options:

```text
-windowed -w 852 -h 480 -netconport 2000
```

Start the game normally through Steam and leave it open. Use a windowed game,
keep it visible, and avoid interfering desktop input during automated actions.
The Python runtime applies benchmark cvars, including the script permission and
fixed input settings. An attached run can load a different chamber; use it in a
dedicated testing session rather than during an unrelated playthrough.

## Windows

The [Windows runtime](../pbench/configs/runtime/windows.yaml) has
`launch_game: false`, `display_backend: windows`, and netconsole port 2000.
Adjust the title in a local YAML if your window is not
`PORTAL 2 - Direct3D 9`. Copying a config to another folder also requires updating
its relative runtime/map paths.

Run the [short random check](../pbench/configs/examples/desktop_smoke_windows.yaml):

```powershell
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_windows.yaml
```

No model key or API connection is needed. For a paid model run, see
[usage](usage.md#model-configuration).

## Linux

Use Steam's **native Linux game**, not a Windows installation or a forced Proton
build. The current input/capture backend uses X11; use an Xorg/X11 session and
run Python as the same desktop user that opened the game.

On Debian/Ubuntu x86-64, install host tools from the checkout root:

```sh
sudo apt update
xargs -a requirements/apt-linux.txt sudo apt install -y
```

The list includes the scheduler's X11/process tools. Xvfb is retained for optional
managed workers; the normal desktop example does not start an Xvfb instance.
Python's platform-specific input libraries are installed by pip.

The [Linux desktop runtime](../pbench/configs/runtime/linux_desktop.yaml) uses
`launch_game: false`, `display_backend: x11`, native pause, and console port 2000.
It selects display `:0` by default. Check your terminal:

```sh
echo "$DISPLAY"
```

If it is `:1` or `:1.0`, add `display_id: 1` under `runtime` in a local copy,
and point your local experiment YAML at that copy. Remote/headless terminals
without access to the authenticated desktop are not equivalent to the desktop
workflow. A pure Wayland session is not supported by this X11 control interface.

Start the game through Steam and run:

```sh
python -m pbench.cli.run_baseline pbench/configs/examples/desktop_smoke_linux.yaml
```

Do not create a new `start` wrapper or enable a timing preload for this workflow.
The existing Steam game handles authentication and native platform launch.

### Native 32-bit game dependencies

First verify that the installed game launches successfully through Steam. A
Windows game directory does not supply Linux client/server libraries. A 64-bit
CUDA setup alone does not supply the game's 32-bit graphics stack.

If your native game/runtime reports missing 32-bit system libraries, this optional
Debian/Ubuntu list provides common dependencies:

```sh
sudo dpkg --add-architecture i386
sudo apt update
xargs -a requirements/apt-linux-i386.txt sudo apt install -y
```

It is not a driver installer. NVIDIA rendering also requires matching 32-bit
graphics/Vulkan user-space libraries. Use your distro's driver/multilib setup;
do not copy arbitrary proprietary library bundles from another host. An old host
may need a supported Steam runtime or newer OS. See [inspection notes](game_packaging.md).

## Single-map check

Both random examples stop after at most 30 seconds of game time or three
action-list interactions. Startup and host overhead can take longer. A normal
time/interaction limit is not a failure to connect and is not a solved chamber.
Use the final `RUN_BASELINE_RESULT` line to find the log directory, then
[score and inspect the run](usage.md#score-and-replay).

Windows also has a manual no-API panel:

```sh
python -m pbench.tools.human_control --control api --netconport 2000 --map-yaml pbench/maps/specs/10704235264380779382_1770609788.yaml
```

The cross-platform random baseline is the primary automated connectivity check.

## Advanced scheduling dependencies

Parallel scheduling code is retained separately from the desktop examples.
Its managed Linux workers start their own games/displays and need a compatible,
appropriately licensed launch environment. Setting `--n-parallel 1` does not
turn `run_suite` into an attach-to-desktop command. Use `run_baseline` above.

Optional native helper build tools are listed in
[apt-linux-build.txt](../requirements/apt-linux-build.txt). No Steam login
replacement, anonymous/null account, or game crack is supplied. Host resource
isolation and UDP shims do not remove Steam account or instance restrictions.

## Troubleshooting and validation scope

- Missing BSP: download/extract the separate map attachment.
- Checksum mismatch: use the BSP version matching the released YAML/manifest.
- Console connection fails: check that Steam launched the game with port 2000.
- VScript not ready: check deployment and restart the game.
- No image/input: check window visibility, resolution, selected display, and focus.
- Provider failure: check the endpoint, matching key, route/model availability,
  and quota. This does not affect the local random agent.
- Linux missing `libuuid.so.1`: check Steam's runtime and `libuuid1:i386`.

Offline tests verify source/configuration behavior. Inspection of native Windows
and Linux Steam files is recorded in [game layout](game_packaging.md#inspected-installations).
It did not launch games or establish that every desktop/build combination works.
