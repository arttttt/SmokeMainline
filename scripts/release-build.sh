#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run in the synchronized Linux checkout. Only selected files go to stdout.
set -euo pipefail
cd "$(dirname "$0")/.."
kind=$1
version=$2
mesa_rev=$3
manager_tag=${4:--}
manager_sha=${5:--}
unset SMOKE_SSH_KEY SMOKE_MANAGER_DIR MESA_RUNTIME
mkdir -p .smoke/tmp
export TMPDIR="$PWD/.smoke/tmp"
work=$(mktemp -d "$TMPDIR/publish.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
exec 3>&1 1>&2

if [[ $kind == system ]]; then
    git archive HEAD:rootfs | docker buildx build --platform linux/arm/v7 \
        --target system-export -f Dockerfile.public --output "type=local,dest=$work" -
    cd "$work"
    grep -Fxq "smokemainline-system $version" packages
    sha256sum packages ./*.deb > SHA256SUMS
    tar -cf - SHA256SUMS packages ./*.deb >&3
    exit
fi

if [[ $kind == manager ]]; then
    git archive HEAD:rootfs | docker buildx build --platform linux/arm/v7 \
        --build-arg "MANAGER_VERSION=$version" --target manager-export \
        -f Dockerfile.public --output "type=local,dest=$work" -
    cd "$work"
    sha256sum mipad-manager.deb > SHA256SUMS
    tar -cf - SHA256SUMS mipad-manager.deb >&3
    exit
fi

if [[ $kind == mesa || $kind == debian ]]; then
    (
        host="$PWD/.smoke/mesa/hosttools/usr"
        export PATH="$host/bin:$PWD/.smoke/mesa/env/bin:$PATH"
        export LD_LIBRARY_PATH="$host/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        cd ../SmokeMesa
        test "$(git rev-parse HEAD)" = "$mesa_rev"
        export ARM_SYSROOT="${ARM_SYSROOT:-$PWD/.smoke/armhf-deb}"
        ./build.sh --build --debian | tee "$work/mesa.log"
        ./scripts/pack-debian.sh "$(sed -n 's/^Debian Mesa: //p' "$work/mesa.log")" > "$work/mesa-dir"
    )
    SMOKE_MESA_DEBS=$(cat "$work/mesa-dir")
    export SMOKE_MESA_DEBS
    grep -Fxq "patches $mesa_rev" "$SMOKE_MESA_DEBS/revision"
    if [[ $kind == mesa ]]; then
        cd "$SMOKE_MESA_DEBS"
        tar -cf - SHA256SUMS revision ./*.deb >&3
        exit
    fi
fi

[[ $kind == kernel || $kind == debian ]]
if [[ $kind == debian && $manager_tag != - ]]; then
    export SMOKE_MANAGER_DIR="$work/manager"
    mkdir "$SMOKE_MANAGER_DIR"
    curl --fail --location --proto '=https' --retry 2 -o "$SMOKE_MANAGER_DIR/mipad-manager.deb" \
        "https://github.com/arttttt/SmokeMainline/releases/download/$manager_tag/mipad-manager.deb"
    echo "$manager_sha  $SMOKE_MANAGER_DIR/mipad-manager.deb" | sha256sum -c -
fi
export LLVM=1 MKBOOTIMG="${MKBOOTIMG:-$PWD/.smoke/boot-tools/mkbootimg}"
export BUSYBOX="${BUSYBOX:-$PWD/.smoke/boot-tools/busybox}"
./build.sh --build --boot-debian > "$work/kernel.json"
kdir=$(python3 -c 'import json,sys; print(json.loads(sys.stdin.readlines()[-1])["output"])' < "$work/kernel.json")
out=$(./scripts/release.sh "$kdir" "$kind")
cd "$out"
if [[ $kind == kernel ]]; then
    tar -cf - SHA256SUMS kernel-release boot.img smokemainline-kernel.deb >&3
else
    tar -cf - SHA256SUMS SmokeMainline-mocha.zip INSTALL.md packages.tsv mesa-revision recipe-commit >&3
fi
