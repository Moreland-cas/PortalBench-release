#!/bin/bash
# PBENCH_GPU_PLACEMENT_V1: explicit GPU requests fail if isolation is unavailable.
set -euo pipefail
scriptdir="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
PORT="${1:-5000}"
W="${PORTAL2_WIDTH:-852}"; H="${PORTAL2_HEIGHT:-480}"
GAME_LAUNCHER="${PBENCH_PORTAL2_LAUNCHER:-$scriptdir/portal2.sh}"

with_gpu() {
    if ! [[ "${PBENCH_GPU:-}" =~ ^[0-9]+$ ]] || [ ! -c "/dev/nvidia${PBENCH_GPU}" ]; then
        echo "Invalid or missing NVIDIA device minor: ${PBENCH_GPU:-unset}" >&2
        exit 78
    fi
    if ! unshare --user --map-root-user --mount true 2>/dev/null; then
        echo "Explicit GPU placement requires working user/mount namespaces" >&2
        exit 78
    fi
    exec unshare --user --map-root-user --mount bash -c '
        KEEP=$1; shift
        for d in /dev/nvidia[0-9]*; do
            [ -e "$d" ] || continue
            if [ "${d#/dev/nvidia}" != "$KEEP" ]; then
                mount --bind /dev/null "$d" || exit 78
            fi
        done
        exec "$@"' _ "$PBENCH_GPU" "$@"
}

if [ "${1:-}" = "--pbench-check-gpu" ]; then
    with_gpu true
fi
if [ -n "${PBENCH_GPU:-}" ]; then
    with_gpu \
        "$GAME_LAUNCHER" \
        -game portal2 -vulkan -netconport "$PORT" -windowed -height "$H" -width "$W"
fi
exec "$GAME_LAUNCHER" \
    -game portal2 -vulkan -netconport "$PORT" -windowed -height "$H" -width "$W"
