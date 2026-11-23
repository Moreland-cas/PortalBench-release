#!/bin/sh
# Build the 32-bit bind() shim preloaded into portal2_linux (linux32 game).
set -e
cd "$(dirname "$0")"
mkdir -p build
gcc -m32 -shared -fPIC -O2 -Wall -Wextra \
    -o build/libportshim32.so portshim.c -ldl
echo "built $(pwd)/build/libportshim32.so"
