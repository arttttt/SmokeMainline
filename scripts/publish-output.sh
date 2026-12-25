#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Move a finished stage to output/NAME-XXXXXXXX and remove the earlier results with that name.
set -euo pipefail
stage=$1
out="${stage%/*}/$2-${stage##*.}"
mv "$stage" "$out"
for old in "${out%-*}"-????????; do
    [[ $old == "$out" ]] || rm -rf -- "$old"
done
printf '%s\n' "$out"
