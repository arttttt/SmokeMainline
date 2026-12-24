#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Install and restore k0 in a disposable system. Run as root in an empty
# directory on a tablet with: driver, loader.k0 and the files latest.json,
# k0-working.bin and kernel.zip of a kernel release.
# One sparse file stands for eMMC. Real partitions are only read for GPT.
set -euo pipefail
[[ ${1:-} == inside ]] || exec unshare --mount --propagation private "$0" inside "$PWD"
cd "$2"
[[ -f driver && -f kernel.zip && ! -e disk ]]
top=$PWD root=$PWD/root
loops=()
cleanup() {
    cd /
    umount -R "$root" 2>/dev/null || :
    for device in "${loops[@]}"; do losetup -d "$device" || :; done
    rm -f "$top/disk"
}
trap cleanup EXIT
real=/sys/block/mmcblk0
sectors=$(<"$real/size")
truncate -s "$((sectors * 512))" disk
dd if=/dev/mmcblk0 of=disk bs=512 count=34 conv=notrunc status=none
dd if=/dev/mmcblk0 of=disk bs=512 count=33 skip="$((sectors - 33))" seek="$((sectors - 33))" conv=notrunc status=none

declare -A loop start size node
attach() { # name, first sector, sectors
    loop[$1]=$(losetup --find --show --offset "$(($2 * 512))" --sizelimit "$(($3 * 512))" disk)
    loops+=("${loop[$1]}")
    blockdev --setrw "${loop[$1]}" # An earlier run may have left it read-only.
}
attach DISK 0 "$sectors"
for path in "$real"/mmcblk0p*; do
    name=$(sed -n s/^PARTNAME=//p "$path/uevent")
    [[ $name == APP || $name == LNX || $name == UDA ]] || continue
    start[$name]=$(<"$path/start") size[$name]=$(<"$path/size") node[$name]=${path##*/}
    attach "$name" "${start[$name]}" "${size[$name]}"
done

mke2fs -q -t ext4 -E lazy_itable_init=1 "${loop[UDA]}"
mkdir -p root
mount "${loop[UDA]}" "$root"
cd "$root"
mkdir -p dev proc sys tmp run etc usr var/lib/mipad-manager etc/systemd/system usr/lib/modules
ln -s usr/bin bin; ln -s usr/sbin sbin; ln -s usr/lib lib
copy() { cp --parents -L "$@" "$root"; }
cp "$top/driver" driver
tools=(/usr/bin/dpkg-deb /usr/bin/tar /usr/bin/bash /usr/sbin/e2fsck /usr/sbin/mke2fs)
copy "${tools[@]}" /etc/mke2fs.conf /etc/smokemainline-release /usr/share/mipad-manager/{protect-lnx,release.pub,smoke-protect-lnx.service}
ldd driver "${tools[@]}" | grep -o '/[^ ]*\.so[^ ]*' | sort -u | while read -r lib; do copy "$lib"; done
cp "$top"/{loader.k0,latest.json,k0-working.bin,kernel.zip} tmp/
{ cat tmp/loader.k0; printf '%s\n' "$(<tmp/latest.json)"; cat tmp/k0-working.bin tmp/kernel.zip; } > tmp/install.k0
mount -t proc proc proc
mount -t tmpfs tmpfs run && mkdir run/smoke
mount -t tmpfs tmpfs dev
mount -t tmpfs tmpfs sys
mknod dev/null c 1 3
mknod dev/loop-control c 10 237
for i in {0..15}; do mknod "dev/loop$i" b 7 "$i"; done
mkdir -p sys/real sys/class/block sys/class/power_supply/battery sys/devices/mmcblk0/device \
    sys/firmware/devicetree/base/chosen
mount -t sysfs sysfs sys/real
fake() { # node, loop, directory
    mkdir -p "$3"
    for f in dev size ro; do ln -s "/sys/real/block/${2##*/}/$f" "$3/$f"; done
    mknod "dev/$1" b 7 "${2#/dev/loop}"
}
fake mmcblk0 "${loop[DISK]}" sys/devices/mmcblk0
echo MMC > sys/devices/mmcblk0/device/type
echo test > sys/devices/mmcblk0/device/cid
for name in APP LNX UDA; do
    dir=sys/devices/mmcblk0/${node[$name]}
    fake "${node[$name]}" "${loop[$name]}" "$dir"
    echo 1 > "$dir/partition"
    echo "${start[$name]}" > "$dir/start"
    echo "PARTNAME=$name" > "$dir/uevent"
    ln -s "/$dir" "sys/class/block/${node[$name]}"
done
echo Battery > sys/class/power_supply/battery/type
echo 80 > sys/class/power_supply/battery/capacity
mkdir pkg && (cd pkg && python3 -m zipfile -e ../tmp/kernel.zip . && dpkg-deb --extract smokemainline-kernel.deb x)
mv pkg/x/usr/lib/modules modules
mv pkg/boot.img boot.img
rm -r pkg
RELEASE=$(ls modules)
export RELEASE

lnx=${loop[LNX]} app=${loop[APP]} config=etc/smokemainline/k0
chosen=sys/firmware/devicetree/base/chosen/k0,boot-result
run() { chroot . /driver "$@" 2>>/tmp/k0-install.log; }
fail() { echo "FAIL $*"; tail -5 /tmp/k0-install.log; exit 1; }
status() { local got; got=$(run status); [[ $got == "$1"* ]] || fail "status '$got', expected '$1'"; }
session() { # Start a new boot. An argument names the source of the kernel.
    cat /proc/sys/kernel/random/uuid > run/boot_id
    mountpoint -q proc/sys/kernel/random/boot_id || mount --bind run/boot_id proc/sys/kernel/random/boot_id
    rm -f "$chosen"
    if [[ -n ${1:-} ]]; then run report "$1"; fi
}
plain() { blockdev --setrw "$lnx"; dd if=/dev/zero of="$lnx" bs=1M status=none 2>/dev/null || :
          dd if=boot.img of="$lnx" conv=fsync status=none; }
app() { mkdir -p run/app; mount "$app" run/app; (cd run/app && eval "$1"); umount run/app; }
install() { # package, "ask" when APP needs consent
    local token='' code=0
    token=$(run preview "$1") || code=$?
    if [[ ${2:-} == ask ]]; then
        [[ $code == 41 && $token == erase-* ]] || fail "consent, got $code"
        run preview "$1" "$token" || fail "approved preview"
    else [[ $code == 0 ]] || fail "preview returned $code"; fi
    run apply > run/last || fail "apply returned $?"
    status reboot
    session app
    status "working 2026.12.23"
    [[ $(run status | wc -w) == 4 && -e run/smoke/k0-working && ! -e var/lib/mipad-manager/k0-reboot ]] ||
        fail "unfinished installation"
    echo "ok   $test ($SECONDS s)"
}
full=/tmp/install.k0
case_() { test=$1; SECONDS=0; }
damage() { dd if=/dev/zero of="$1" bs=4096 count="$2" seek="$3" conv=fsync status=none; }
unlock() { blockdev --setrw "$lnx"; }
lock() { blockdev --setro "$lnx"; }

: > /tmp/k0-install.log
session
cp -a modules/. usr/lib/modules/

case_ "first installation over an Android system"
mke2fs -q -t ext4 -L system "$app"
plain; status plain; install "$full" ask

case_ "Debian reinstalled, APP and kernels stay"
rm -rf "$config" var/lib/mipad-manager/* etc/systemd/system/*
plain; session; status plain; install "$full"

case_ "plain kernel in LNX, k0 configuration left"
plain; lock; session; status "restore interrupted"; install "$full"

case_ "torn LNX"
unlock; damage "$lnx" 64 100; lock; session app; status "restore"; install "$full"

case_ "emergency kernel started"
session embedded; status "restore embedded"; install "$full"

case_ "selected kernel damaged"
app 'echo damaged > kernels/kernel-*/zImage'; session app 2>/dev/null; status "restore"; install "$full"

case_ "modules removed"
rm -r usr/lib/modules/*; session app; status "restore"; install "$full"

case_ "spent attempt record"
printf K0TRY | dd of="$app" bs=512 seek="$((size[APP] - 2048))" conv=notrunc,fsync status=none
session app; status "restore"; install "$full"

case_ "Mesa update interrupted earlier"
mkdir var/lib/mipad-manager/pending; echo mesa > var/lib/mipad-manager/pending/component
session embedded; status "restore embedded"; install "$full"
[[ -e var/lib/mipad-manager/pending ]] || fail "deleted another update"
rm -r var/lib/mipad-manager/pending

case_ "APP superblock lost"
session app; app 'echo mine > marker'; damage "$app" 1 0; status "restore"; install "$full" ask
app 'grep -q mine marker' || fail "a repairable APP was formatted"

case_ "APP overwritten"
session app; dd if=/dev/urandom of="$app" bs=1M count=64 conv=fsync status=none
status "restore"; install "$full" ask

case_ "APP changed after the check"
session embedded; run preview "$full"; app 'touch changed'
if run apply; then fail "used an outdated check"; fi
status "restore"; install "$full"

total=$(sed -n 's/^syncs //p' run/last)
echo "syncs in one installation: $total"
# The last files are each written in place, so stop after every one of them.
last=$((total - 11))
for cut in $(seq 1 9 "$((last - 1))") $(seq "$last" "$total"); do
    case_ "power lost after sync $cut"
    session embedded
    run preview "$full" || fail preview
    rc=0; CUT=$cut run apply >/dev/null || rc=$?
    [[ $rc == 80 ]] || fail "cut returned $rc"
    lock; session
    status "restore"
    ask=''; code=0; run preview "$full" >/dev/null || code=$?
    [[ $code != 41 ]] || ask=ask
    install "$full" $ask
done
echo "all passed"
