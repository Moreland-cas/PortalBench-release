#!/usr/bin/env bash
set -euo pipefail

scriptdir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cmake -S "$scriptdir" -B "$scriptdir/build"
cmake --build "$scriptdir/build"
