#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Keep the entire rootfs build and filesystem packing inside Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
revision=$(git rev-parse HEAD)
mesa=$(realpath "${SMOKE_MESA_DEBS:?Set SMOKE_MESA_DEBS to the SmokeMesa armhf package directory}")
(cd "$mesa" && sha256sum --check SHA256SUMS >&2)
mkdir -p output
stage=$(mktemp -d "$PWD/output/.debian.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
# Use the same committed tree for Docker and the recorded revision.
git archive "$revision:rootfs" | docker buildx build \
    --build-context "smokemesa=$mesa" \
    --platform linux/arm/v7 --target artifact \
    --build-arg "ROOTFS_MIB=${ROOTFS_MIB:-2048}" --progress plain --output "type=local,dest=$stage" - >&2
(cd "$stage" && sha256sum --check SHA256SUMS >&2)
printf '%s\n' "$revision" > "$stage/recipe-commit"
out="$PWD/output/debian-armhf-${stage##*.}"
mv "$stage" "$out"
trap - EXIT
printf '%s\n' "$out"
