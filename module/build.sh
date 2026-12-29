#!/bin/sh
# Builds editor-link.so for the Move. Usage: ZIG=/path/to/zig ./build.sh
cd "$(dirname "$0")" && exec "${ZIG:-zig}" cc -target aarch64-linux-gnu.2.35 -mcpu=cortex_a72 -O2 -g0 -Wall -Wextra -Werror \
  -shared -fPIC -fvisibility=hidden -fno-sanitize=all -o editor-link/editor-link.so editor_link.c
