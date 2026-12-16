#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Produce a local candidate. Nothing is flashed or uploaded.
set -euo pipefail
cd "$(dirname "$0")/.."
rev=$(git rev-parse HEAD)
kdir=$(realpath "${1:?Pass the output directory from a public --boot-debian build}")
kind=${2:-debian}
test -z "${SMOKE_SSH_KEY:-}" || { echo "Unset SMOKE_SSH_KEY for public builds." >&2; exit 1; }
python3 - "$kdir" "$rev" <<'PY'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

directory, revision = Path(sys.argv[1]), sys.argv[2]
info = json.loads((directory / 'build-info.json').read_text())
if not (info.get('public') and info['boot_debian']) or info['dirty'] or info['kernel_override']:
    raise SystemExit("Require a clean public boot build for the locked Linux base")
inputs = info['boot_image']['input_sha256']
if 'bcm4350.hcd' not in inputs or 'host.pub' in inputs or 'probe' in inputs:
    raise SystemExit("Unexpected firmware or development files in boot image")
subprocess.run(['git', 'diff', '--exit-code', '--quiet', info['patches_commit'], revision,
                '--', 'patches', 'series', 'kernel.lock', 'scripts/init-debian',
                'scripts/bootimg.py', 'scripts/build.py', 'scripts/kbuild.py',
                'scripts/recipe.py', 'rootfs/firmware/mocha'], check=True)
files = info['sha256']
actual = {str(f.relative_to(directory)) for f in (directory / 'lib/modules').rglob('*') if f.is_file()}
if not actual or actual != {f for f in files if f.startswith('lib/modules/')}:
    raise SystemExit("Kernel module file list mismatch")
for name in actual | {'boot-test.img'}:
    if hashlib.sha256((directory / name).read_bytes()).hexdigest() != files[name]:
        raise SystemExit(f"Checksum mismatch: {name}")
PY
mkdir -p output
stage=$(mktemp -d "$PWD/output/.candidate.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
if [[ $kind == kernel ]]; then
    git archive "$rev:rootfs" | docker buildx build --platform linux/arm/v7 \
        --build-context "smokekernel=$kdir/lib/modules" -f Dockerfile.public \
        --target kernel-export --output "type=local,dest=$stage" - >&2
    test -d "$kdir/lib/modules/$(cat "$stage/kernel-release")"
    cp "$kdir/boot-test.img" "$stage/boot.img"
    (cd "$stage" && sha256sum boot.img kernel-release smokemainline-kernel.deb > SHA256SUMS)
    out="$PWD/output/kernel-${stage##*.}"
    mv "$stage" "$out"
    trap - EXIT
    echo "$out"
    exit
fi
[[ $kind == debian ]]
mesa=$(realpath "${SMOKE_MESA_DEBS:?Set SMOKE_MESA_DEBS}")
version=$(date -u -d "@$(git log -1 --format=%ct -- rootfs/apps/mipad-manager)" +%Y.%m.%d)
manager=(--build-arg "MANAGER_VERSION=$version")
if [[ -n ${SMOKE_MANAGER_DIR:-} ]]; then
    manager=(--build-context "signedmanager=$SMOKE_MANAGER_DIR" --build-arg MANAGER_SOURCE=signedmanager)
fi
git archive "$rev:rootfs" | docker buildx build "${manager[@]}" --platform linux/arm/v7 \
    --build-context "smokemesa=$mesa" --build-context "smokekernel=$kdir/lib/modules" \
    -f Dockerfile.public --target artifact \
    --progress plain --output "type=local,dest=$stage" - >&2
test -d "$kdir/lib/modules/$(cat "$stage/kernel-release")"
cp "$kdir/boot-test.img" "$stage/boot.img"
git show "$rev:INSTALL.md" > "$stage/INSTALL.md"
printf '%s\n' "$rev" > "$stage/recipe-commit"
git archive "$rev" installer | tar -x -C "$stage"
python3 "$stage/installer/pack.py" "$stage"
rm -rf "$stage/installer"
(cd "$stage" && sha256sum SmokeMainline-mocha.zip boot.img debian-armhf.img packages.tsv kernel-release \
    mipad-manager.deb smokemainline-kernel.deb mesa-revision recipe-commit INSTALL.md \
    > SHA256SUMS && sha256sum --check SHA256SUMS >&2)
out="$PWD/output/debian-gnome-${stage##*.}"
mv "$stage" "$out"
trap - EXIT
printf '%s\n' "$out"
