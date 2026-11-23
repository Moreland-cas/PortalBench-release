# Authenticated Steam game setup

The public workflow uses a normal purchased game: sign into Steam, open Portal 2,
and connect the Python runner to that existing process. It does not require
repacking the game or replacing Steam authentication.

## Directory layout

```text
Portal 2/                         # Installed by Steam for the target OS
  portal2.exe                     # Windows entry point
  portal2.sh                      # Linux launcher, if installed for that OS
  portal2_linux                   # Native Linux executable in inspected build
  bin/linux32/                    # Matching native Linux libraries
  portal2/
    gameinfo.txt
    bin/                          # Platform-specific client/server libraries
    maps/pbench_maps/             # Separately supplied benchmark BSPs
    scripts/vscripts/
      mapspawn.nut                # Benchmark entry; back up custom scripts first
      pbench/                     # Instrumentation and third-party libraries
  portal2_dlc1/
  portal2_dlc2/
```

Deploy only the custom BSPs and VScript using `scripts/install_assets.py`.
The desktop runtimes use `launch_game: false` and `use_speedhack: false`.
They neither invoke a custom `start` wrapper nor inject time-control libraries.
The game remains in its authenticated Steam session.

The runtime configures benchmark cvars, including `sv_cheats 1` for script
commands and fixed input/camera settings. This is an engine console permission,
not a Steam login bypass. These settings are part of the benchmark profile.

## Retained advanced code

Parallel scheduling, GPU resource isolation, the port shim, and optional timing
helper sources remain in the repository. Resource isolation and timing are
separate from authentication. No anonymous/null Steam identity implementation,
authentication-replacement library, or game crack is supplied or configured.

The documented path uses one already-open game at a time. Parallel workers
require a separately suitable, legitimately authenticated launch environment;
this release does not promise that a single Steam account can run concurrent
game instances. Advanced build tools are listed in
[apt-linux-build.txt](../requirements/apt-linux-build.txt), but are unnecessary
for the default desktop smoke test.

## Inspected installations

On 2026-11-23, native Linux and Windows Steam directories were inspected
without modifying them or launching their games:

| Item | Linux installation | Windows installation |
| --- | --- | --- |
| Steam App ID | 620 | 620 |
| Steam build ID | 23973718 | 25240193 |
| `portal2.sh` | Identical SHA-256 | Identical SHA-256 |
| `portal2/gameinfo.txt` | Same after CRLF/LF normalization | Same after normalization |
| `portal2/steam.inf` | Same after normalization | Same after normalization |
| Root `portal2_linux` | Identical SHA-256; ELF32 x86 | Identical file present |
| Native client/server | Linux `.so` libraries | Windows `.dll`; Linux libraries absent |
| Benchmark deployment at inspected root | No custom launcher/maps/VScript | Custom maps and VScript present |

Matching entry files do not establish that complete depots or engine builds
are identical. In particular, a Windows directory containing `portal2_linux`
does not constitute a complete Linux installation.

The inspected Linux host used glibc 2.31; its client/server libraries declared
GLIBC requirements through 2.29. A direct-shell dependency check found
`libuuid.so.1` unresolved for those libraries. Steam may supply a different
library path, so this does not establish whether its normal Steam launch works.
The optional [i386 dependency list](../requirements/apt-linux-i386.txt) includes
`libuuid1:i386` for users whose native runtime reports this missing dependency.

The full historical packaged game was not found at that native Steam root,
so its proprietary engine files have not been fully compared or reconstructed.
This release documents authenticated Steam testing rather than reproducing
that historical package. Offline tests and native helper builds are not live
validation of graphics, input, Steam authentication, or account concurrency.
