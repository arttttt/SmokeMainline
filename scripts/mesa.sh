#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build a small ARMv7 Mesa for the temporary GK20A test environment.
set -euo pipefail
cd "$(dirname "$0")/.."
work="$PWD/.smoke/mesa"
mkdir -p "$work"
cd "$work"
sysroot=$(realpath "${ARM_SYSROOT:-$work/sysroot}")
test -d "$sysroot/usr/lib/arm-linux-gnueabihf/pkgconfig" || {
    echo 'Set ARM_SYSROOT to a Debian armhf development sysroot' >&2
    exit 1
}
version=26.3.2
fix=c4ab4610147ea70bd04a1dd192c67482d59e09c1
archive=mesa-$version.tar.xz
src=mesa-$version-tegra
fetch() {
    if [[ ! -s $1 ]]; then
        curl -fLsS --retry 2 "$2" -o "$1.part"
        mv "$1.part" "$1"
    fi
    echo "$3  $1" | sha256sum --check
}
fetch "$archive" "https://archive.mesa3d.org/$archive" \
    a517285df253e605b5f5cb3ed600c2b2d44540e32ce46aa118d244bec89b103d
fetch c4ab.patch "https://gitlab.freedesktop.org/mesa/mesa/-/commit/$fix.patch" \
    cd3e9ec3397c6c2f1f07743ef11d1f19450a2265e1b46a5e7b8cd889fb828af0
patches="$work/../../patches/mesa"
mapfile -t series < "$patches/series"
inputs=(c4ab.patch "$patches/series")
for entry in "${series[@]}"; do inputs+=("$patches/$entry"); done
digest=$(sha256sum "${inputs[@]}" | sha256sum | cut -d' ' -f1)
if [[ ! -f $src/.smoke-series || $(<"$src/.smoke-series") != "$digest" ]]; then
    tmp=$(mktemp -d "$work"/unpack.XXXXXXXX)
    tar -xf "$archive" -C "$tmp"
    patch --batch --fuzz=0 -p1 -d "$tmp/mesa-$version" < c4ab.patch
    for entry in "${series[@]}"; do
        patch --batch --fuzz=0 -p1 -d "$tmp/mesa-$version" < "$patches/$entry"
    done
    # Keep timestamps of unchanged sources so Ninja can reuse previous objects.
    mkdir -p "$src"
    rsync -rc "$tmp/mesa-$version/" "$src/"
    printf '%s\n' "$digest" > "$src/.smoke-series"
    rm -rf -- "$tmp"
fi
cat > armhf.ini <<EOF
[binaries]
c = ['clang', '--target=arm-linux-gnueabihf', '--sysroot=$sysroot', '--gcc-toolchain=$sysroot/usr']
cpp = ['clang++', '--target=arm-linux-gnueabihf', '--sysroot=$sysroot', '--gcc-toolchain=$sysroot/usr']
c_ld = 'lld'
cpp_ld = 'lld'
ar = 'llvm-ar'
strip = 'llvm-strip'
pkg-config = 'pkg-config'
[properties]
sys_root = '$sysroot'
pkg_config_libdir = ['$sysroot/usr/lib/arm-linux-gnueabihf/pkgconfig', '$sysroot/usr/share/pkgconfig']
[host_machine]
system = 'linux'
cpu_family = 'arm'
cpu = 'cortex-a15'
endian = 'little'
[built-in options]
c_args = ['-mcpu=cortex-a15', '-mfloat-abi=hard']
cpp_args = ['-mcpu=cortex-a15', '-mfloat-abi=hard']
EOF
build=build
stage=stage
platform=
glvnd=disabled
case ${1:-} in
    '') ;;
    --desktop)
        build=build-desktop
        stage=stage-desktop
        platform=wayland
        glvnd=enabled
        ;;
    *) echo "Usage: $0 [--desktop]" >&2; exit 2 ;;
esac
meson setup --reconfigure "$build" "$src" --cross-file armhf.ini --prefix=/usr --libdir=lib \
    --buildtype=minsize --strip --wrap-mode=nofallback -Db_ndebug=true \
    -Dplatforms="$platform" -Degl-native-platform=surfaceless -Dglx=disabled -Dglvnd="$glvnd" \
    -Degl=enabled -Dgbm=enabled -Dgles2=enabled -Dgles1=disabled \
    -Dgallium-drivers=nouveau,tegra -Dvulkan-drivers= -Dllvm=disabled \
    -Dgallium-va=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dzstd=disabled -Dshared-glapi=enabled
ninja -C "$build" -j "${JOBS:-6}"
DESTDIR="$work/$stage" meson install -C "$build" --no-rebuild
if [[ $glvnd == enabled ]]; then
    out=$(mktemp -d "$work"/desktop.XXXXXXXX)
    mkdir "$out/gbm"
    cp -L "$stage"/usr/lib/{libgbm.so.1,libEGL_mesa.so.0,libgallium-$version.so} "$out/"
    cp -L "$stage/usr/lib/gbm/dri_gbm.so" "$out/gbm/"
    cp "$stage/usr/share/glvnd/egl_vendor.d/50_mesa.json" "$out/"
    (cd "$out"; sha256sum ./*.so* gbm/*.so 50_mesa.json > SHA256SUMS)
    echo "Desktop Mesa: $out"
    exit 0
fi
# Collect the ARM runtime only. The kernel, module and firmware stay separate.
clang --target=arm-linux-gnueabihf --sysroot="$sysroot" --gcc-toolchain="$sysroot/usr" \
    -mcpu=cortex-a15 -mfloat-abi=hard -fuse-ld=lld -Os -Wall -Werror -s \
    -Istage/usr/include -Lstage/usr/lib -Wl,-rpath-link,"$work/stage/usr/lib" \
    -I"$sysroot/usr/include/libdrm" "$work/../../scripts/mesa-probe.c" \
    "$work/../../scripts/mesa-show.c" -lEGL -lGLESv2 -lgbm -ldrm -lm -o stage/probe
mkdir -p runtime
cp -L stage/probe stage/usr/lib/{libgbm.so.1,libEGL.so.1,libGLESv2.so.2,libgallium-$version.so,gbm/dri_gbm.so} runtime/
for lib in ld-linux-armhf.so.3 libc.so.6 libm.so.6 libdrm.so.2 libexpat.so.1 libz.so.1 libgcc_s.so.1 libstdc++.so.6; do
    cp -L "$sysroot/usr/lib/arm-linux-gnueabihf/$lib" runtime/
done
echo "Set MESA_RUNTIME=$work/runtime for --boot-gpu"
