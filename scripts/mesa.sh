#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Keep the kernel-side entry point. SmokeMesa owns the sources and recipe.
set -euo pipefail
export SMOKE_MAINLINE
SMOKE_MAINLINE=$(cd "$(dirname "$0")/.." && pwd -P)
mesa=${SMOKE_MESA:-"$SMOKE_MAINLINE/../SmokeMesa"}
if [[ ! -x "$mesa/build.sh" || ! -f "$mesa/mesa.lock" ]]; then
    echo "Set SMOKE_MESA to a SmokeMesa checkout on the patches branch" >&2
    exit 1
fi
if [[ -z ${ARM_SYSROOT:-} ]]; then
    export ARM_SYSROOT="$SMOKE_MAINLINE/.smoke/mesa/sysroot"
fi
case "$#:${1:-}" in
    0:) exec "$mesa/build.sh" --build --boot ;;
    1:--desktop) exec "$mesa/build.sh" --build ;;
    *) echo "Usage: $0 [--desktop]" >&2; exit 2 ;;
esac
