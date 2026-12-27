#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Interrupt offline updates in a disposable system. Run as root in an empty
# directory on a tablet with the built mipad-update, cut.so and the folders
# kernel, mesa and system. Each folder holds the files of a signed release
# including latest.json. An ordinary file stands for LNX. COMPONENTS limits
# the part that takes minutes.
set -euo pipefail
[[ ${1:-} == inside ]] || exec unshare --mount --propagation private "$0" inside "$PWD"
cd "$2"
[[ -f mipad-update && -f cut.so && -f kernel/kernel.zip && ! -e root ]]
top=$PWD root=$PWD/root loop=''
cleanup() {
    cd /
    umount -R "$root" 2>/dev/null || :
    [[ -z $loop ]] || losetup -d "$loop"
}
trap cleanup EXIT

# The programs and libraries of the real system, read-only.
mkdir -p root/{host,dev,proc,sys,tmp,run,etc/apt/{apt.conf.d,sources.list.d,preferences.d},usr/{bin,sbin,share},usr/lib/modules,var/lib/{dpkg/{info,updates,triggers},mipad-manager},var/cache,var/log}
for dir in bin sbin lib; do ln -s "usr/$dir" "root/$dir"; done
for pair in /:host /usr/bin:usr/bin /usr/sbin:usr/sbin; do
    mount --bind "${pair%:*}" "root/${pair#*:}"
    mount -o remount,bind,ro "root/${pair#*:}"
done
printf '#!/bin/sh\necho "$@" >> /run/reboots\n' > systemctl
chmod 755 systemctl
mount --bind systemctl root/usr/bin/systemctl
cp -L /lib/ld-linux-armhf.so.3 root/usr/lib/
cp -a /usr/share/dpkg /usr/share/mipad-manager root/usr/share/
cp /etc/{passwd,group,smokemainline-release} root/etc/
cp cut.so mipad-update root/
mount -t proc proc root/proc
mount -t tmpfs tmpfs root/run
mount -t tmpfs tmpfs root/dev
mount -t tmpfs tmpfs root/sys
mkdir -p root/run/smoke root/sys/class/{block,power_supply/battery} root/sys/firmware/devicetree/base/chosen root/sys/devices/mmcblk0/device
printf 'xiaomi,mocha\0nvidia,tegra124\0' > root/sys/firmware/devicetree/base/compatible
echo Battery > root/sys/class/power_supply/battery/type
echo MMC > root/sys/devices/mmcblk0/device/type
mknod root/dev/null c 1 3

# Two kernels. The old one differs in a byte of its initramfs.
(cd kernel && python3 -m zipfile -e kernel.zip .)
new=$(dpkg-deb -f kernel/smokemainline-kernel.deb Version) old=7.3.0-smoke-old older=7.3.0-smoke-older
dpkg-deb --extract kernel/smokemainline-kernel.deb pkg
mkdir modules
mv "pkg/usr/lib/modules/$new" modules/
for release in "$old" "$older"; do mkdir "modules/$release"; echo "$release" > "modules/$release/modules.dep"; done
mkdir -p oldpkg/DEBIAN oldpkg/usr/lib/modules
cp -a "modules/$old" oldpkg/usr/lib/modules/
printf 'Package: smokemainline-kernel\nVersion: %s\nArchitecture: armhf\nMaintainer: test <test@example.org>\nDescription: test\n' "$old" > oldpkg/DEBIAN/control
dpkg-deb --root-owner-group --build oldpkg old.deb >/dev/null
cp kernel/boot.img old.img
python3 - <<'PY'
import struct
with open('old.img', 'r+b') as f:
    size = struct.unpack_from('<I', f.read(12), 8)[0]
    f.seek(2048 + (size + 2047 & ~2047) + 64)
    byte = f.read(1)
    f.seek(-1, 1)
    f.write(bytes([byte[0] ^ 1]))
PY
truncate -s 20M lnx
loop=$(losetup --find --show lnx)
mknod "root/dev/mmcblk0p22" b 7 "${loop#/dev/loop}"
mkdir root/sys/devices/mmcblk0/mmcblk0p22
node=root/sys/devices/mmcblk0/mmcblk0p22
echo 1 > "$node/partition"; echo 0 > "$node/ro"; echo 40960 > "$node/size"; echo PARTNAME=LNX > "$node/uevent"
ln -s /sys/devices/mmcblk0/mmcblk0p22 root/sys/class/block/mmcblk0p22

# The package database holds only what the updates depend on.
mesa='libegl-mesa0 libgbm1 libgl1-mesa-dri libglx-mesa0 mesa-libgallium'
version=$(dpkg-query -W -f '${Version}' mesa-libgallium)
MESA=$mesa VERSION=$version python3 - <<'PY'
import os, re
names = os.environ['MESA'].split()
rows = {re.search('^Package: (.*)', r, re.M)[1]: r for r in open('/var/lib/dpkg/status').read().strip().split('\n\n')}
keep = set(names) | {'mipad-manager', 'libc-bin', 'systemd', 'udev', 'init-system-helpers'}
for name in names:
    for field in re.findall('^(?:Pre-)?Depends: (.*)', rows[name], re.M):
        keep |= {re.split('[ :(]', part.strip())[0] for part in re.split('[,|]', field)}
text = '\n\n'.join(r for n, r in rows.items() if n in keep) + '\n\n'
open('root/var/lib/dpkg/status', 'w').write(text.replace(os.environ['VERSION'], '1.0-0smoke1'))
PY
for name in $mesa; do cp -a "/var/lib/dpkg/info/$name:armhf".* root/var/lib/dpkg/info/; done
echo armhf > root/var/lib/dpkg/arch

run() { env -i PATH=/usr/bin:/usr/sbin HOME=/ LD_LIBRARY_PATH=/host/usr/lib/arm-linux-gnueabihf "${env[@]}" chroot root "$@"; }
env=(A=)
touch $(sed -n 's/^Package: \(.*\)/\1/p' root/var/lib/dpkg/status | while read -r name; do
    for file in "$name" "$name:armhf"; do echo "root/var/lib/dpkg/info/$file.list"; done; done)
run dpkg -i --force-depends /host"$top"/old.deb >/dev/null
cp -a root/var/lib/dpkg dpkg.start
plain() { dd if="$1" of="$loop" bs=1M conv=fsync status=none; }
fail() { echo "FAIL $test: $*"; tail -5 log; exit 1; }
boot() { # Start the kernel that LNX holds. It must have its modules.
    release=$old
    if cmp -s -n "$(stat -c %s kernel/boot.img)" kernel/boot.img "$loop"; then release=$new
    else cmp -s -n "$(stat -c %s old.img)" old.img "$loop" || fail "LNX holds no kernel"; fi
    # A stopped dpkg leaves copies that nothing loads.
    [[ ${1:-} == lost ]] || diff -r ${1:+-x "$1"} "modules/$release" "root/usr/lib/modules/$release" >/dev/null || fail "$release has no modules"
    umount root/proc/sys/kernel/osrelease 2>/dev/null || :
    echo "$release" > root/run/osrelease
    mount --bind root/run/osrelease root/proc/sys/kernel/osrelease
}
data=root/var/lib/mipad-manager
reset() {
    rm -rf root/system-update root/var/lib/dpkg root/usr/lib/modules "$data" root/run/smoke/* root/run/reboots
    mkdir root/usr/lib/modules "$data"
    cp -a dpkg.start root/var/lib/dpkg
    cp -a "modules/$old" "modules/$older" root/usr/lib/modules/
    echo "$older" > "$data/old-modules"
    charge 80 Charging
    plain old.img
    boot
}
charge() { echo "$1" > root/sys/class/power_supply/battery/capacity; echo "$2" > root/sys/class/power_supply/battery/status; }
helper() { run /mipad-update "$@" >>log 2>&1; }
stage() {
    { printf '%s\n' "$(<"$1/latest.json")"; cat "${files[@]/#/$1/}"; } | helper stage "$1"
}
offline() { # Sets rc. Extra arguments are for cut.so.
    rm -f root/run/count
    env=(LD_PRELOAD=/cut.so CUT_COUNT=/run/count "$@")
    rc=0
    { setsid --wait env -i PATH=/usr/bin:/usr/sbin HOME=/ LD_LIBRARY_PATH=/host/usr/lib/arm-linux-gnueabihf \
        "${env[@]}" chroot root /mipad-update offline >>log 2>&1; } 2>/dev/null || rc=$?
    env=(A=)
}
finished() { # component
    [[ -L root/system-update || -e $data/pending ]] && fail "unfinished"
    [[ $(<"$data/result") == "$1 OK" && -s $data/$1.sequence ]] || fail "result $(<"$data/result")"
    [[ $(run dpkg-query -W -f '${db:Status-Status}\n' | sort -u) == installed ]] || fail "broken packages"
    boot
    [[ $1 != kernel ]] && return
    [[ $release == "$new" && $(run dpkg-query -W -f '${Version}' smokemainline-kernel) == "$new" ]] || fail "wrong kernel"
    diff -r "modules/$old" "root/usr/lib/modules/$old" || fail "old modules are gone"
    [[ $(ls root/usr/lib/modules | wc -l) == 2 && $(<"$data/old-modules") == "$old" ]] || fail "extra modules"
}
prepare() { reset; stage "$1" || fail "stage returned $?"; [[ -L root/system-update ]] || fail "not scheduled"; }

: > log
for id in ${COMPONENTS-kernel mesa system}; do
    files=("$id.zip")
    [[ $id != system ]] || files=(smokemainline-system.deb smokemainline-system-usb-charge.deb smokemainline-system-cable-power.deb)
    test="$id" SECONDS=0
    prepare "$id"
    cp -a "$data/pending" "$id.pending"
    for _ in 1 2; do # The first run also fills the cache of apt.
        [[ -L root/system-update ]] || prepare "$id"
        offline
        [[ $rc == 0 ]] || fail "returned $rc"
        finished "$id"
    done
    total=$(stat -c %s root/run/count)
    echo "ok   $test, $total changes ($SECONDS s)"
    for i in 1 2 3 4 5 6 7 8 9; do
        cut=$((i < 6 ? total * i / 6 + 1 : total - 9 + i))
        test="$id, power lost at change $cut" SECONDS=0
        reset
        cp -a "$id.pending" "$data/pending"
        ln -s /var/lib/mipad-manager/pending root/system-update
        offline CUT="$cut"
        [[ $rc == 137 ]] || fail "cut returned $rc"
        boot '*.dpkg-*'
        for _ in 1 2; do [[ ! -L root/system-update ]] || offline; done
        finished "$id"
        echo "ok   $test ($SECONDS s)"
    done
done

files=(kernel.zip)
test="left by an older Manager" # Package installed, LNX not written.
prepare kernel
rm root/system-update
run dpkg -i /host"$top"/kernel/smokemainline-kernel.deb >>log 2>&1
boot lost
helper k0-status || :
[[ $(<root/run/smoke/unfinished-update) == kernel ]] || fail "not reported"
rc=0; stage kernel || rc=$?; [[ $rc == 46 ]] || fail "another update returned $rc"
helper resume || fail "resume returned $?"
offline
[[ ! -L root/system-update && ! -e $data/pending ]] || fail unfinished
boot; [[ $release == "$new" ]] || fail "LNX not written"
echo "ok   $test"

test="twice interrupted, then empty battery"
prepare kernel
offline CUT=100; offline CUT=100
[[ ! -L root/system-update && -e $data/pending ]] || fail "expected to wait for the user"
boot '*.dpkg-*'; charge 10 Discharging
rc=0; helper resume || rc=$?; [[ $rc == 20 ]] || fail "resume returned $rc"
charge 80 Charging; helper resume
charge 10 Discharging; offline
[[ ! -L root/system-update && -e $data/pending ]] || fail "files deleted"
charge 80 Charging; helper resume; offline; finished kernel
echo "ok   $test"

test="damaged download"
prepare kernel
truncate -s -1 "$data/pending/kernel.zip"
offline
[[ ! -L root/system-update && ! -e $data/pending ]] || fail "kept useless files"
boot; [[ $release == "$old" ]] || fail "wrong kernel"
stage kernel || fail "cannot repeat"
echo "ok   $test"

test="LNX cannot be verified"
prepare kernel
offline CORRUPT=1
grep -q "old kernel restored" "$data/result" || fail "$(<"$data/result")"
boot; [[ $release == "$old" && ! -e $data/pending ]] || fail "old kernel lost"
stage kernel || fail "cannot repeat"; offline; finished kernel
echo "ok   $test"

files=(mesa.zip)
test="Mesa interrupted, then empty battery"
prepare mesa
offline CUT=150; charge 10 Discharging; offline; finished mesa
echo "ok   $test"

test="Mesa interrupted, files lost"
prepare mesa
offline CUT=150
rm -r root/system-update "$data/pending"
stage mesa || fail "cannot install again"; offline; finished mesa
echo "ok   $test"
echo "all passed"
