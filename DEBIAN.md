# Debian on Mi Pad

Use the `patches` branch. The tablet boots from eMMC and exposes SSH over
USB Ethernet. The kernel, DTB, GPU modules, firmware and optional Mesa
build travel together in `boot-test.img`. You can test another kernel with
`fastboot boot` while keeping the installed Debian system.

## Build on the Linux server

Run from the repository root with Docker Buildx and ARMv7 binfmt support.
Commit any recipe changes first. Docker uses the `rootfs` tree at `HEAD`.
It builds Debian 13 armhf, creates ext4, converts it to Android sparse
format and verifies the decoded filesystem. No host chroot is needed.

```sh
rootfs=$(./scripts/rootfs.sh)
(cd "$rootfs" && sha256sum --check SHA256SUMS)
```

The output includes `debian-armhf.img`, `packages.tsv`, `recipe-commit` and
`SHA256SUMS`. The filesystem defaults to 2048 MiB. To change it, set
`ROOTFS_MIB` before building. It must fit the tablet's userdata partition.
The package versions follow the Debian repositories at build time.

Follow the [boot image instructions](BUILD.md#package-a-test-image-for-fastboot)
for `MKBOOTIMG` and `BUSYBOX`. The init also needs BusyBox `cp`, `mkdir`,
`blockdev`, `umount` and `switch_root`. Follow the [GPU instructions](BUILD.md#run-the-gk20a-and-mesa-checks)
for the firmware and Mesa runtime. Provide one Ed25519 **public** key to
the server. Keep the private key on the workstation.

```sh
export SMOKE_SSH_KEY="$PWD/.smoke/debian/host.pub"
export MESA_RUNTIME="$PWD/.smoke/mesa/runtime"
LLVM=1 ./build.sh --build --boot-debian
```

Menu option **9** selects the same build. The boot image contains the
public key for root login. To change it, rebuild the boot image.
Transfer the verified rootfs and boot image to the workstation.

## Install from the workstation

**Flashing userdata replaces the installed system and deletes user files.**
Save anything you need first. Verify the selected serial in both the
running system and fastboot. Keep UART connected for the initial boot.

```sh
fastboot devices -l
fastboot -s "$SERIAL" boot boot-test.img
```

The [initramfs](scripts/init-debian) looks for the eMMC partition named
`UDA` and makes the partition read-only at the block layer. It mounts ext4
with journal replay disabled to check `/etc/smokemainline-release`. Without the expected marker it returns to fastboot. When a
matching Debian installation exists, this command boots it read-write.

For a **fresh installation only**, write the sparse image and boot the
matching kernel temporarily.

```sh
fastboot -s "$SERIAL" flash userdata debian-armhf.img
fastboot -s "$SERIAL" boot boot-test.img
```

Check SSH and system health using the commands below. Once `findmnt /`
confirms the new ext4 system on eMMC, you can expand it to fill userdata.
On the tablet run

```sh
/usr/lib/systemd/systemd-growfs /
df -h /
systemctl --reboot-argument=bootloader reboot
```

Back in fastboot, install the matching boot image from the workstation

```sh
fastboot -s "$SERIAL" flash boot boot-test.img
fastboot -s "$SERIAL" reboot
```

## Connect over USB

Use the USB Ethernet interface for the selected tablet. Its name can
change on reconnect. IPv6 link-local addressing scopes the connection
to that interface. On macOS, use `networksetup -listallhardwareports`
to find the interface (for example `en17`). Set `IFACE`, `SERIAL` and
`PRIVATE_KEY` in the workstation shell. Compare the SSH host key fingerprint with the one
printed by the tablet on UART before accepting a new host key.

```sh
ssh -6 -o IdentitiesOnly=yes -i "$PRIVATE_KEY" -o HostKeyAlias="smokemainline-$SERIAL" "root@fe80::124%$IFACE"
```

On the tablet check the kernel, root, watchdog and USB connection

```sh
uname -r
findmnt /
systemctl --failed
systemctl show -p RuntimeWatchdogUSec
journalctl -b -k -g 'hardware watchdog|hardware timeout'
cat /sys/class/udc/*/state
```

## Start graphics on demand

```sh
systemctl start smoke-weston
cat /run/smoke-wayland/weston.log
export XDG_RUNTIME_DIR=/run/smoke-wayland WAYLAND_DISPLAY=wayland-0
wayland-info
weston-simple-egl -f -r -o
```

The desktop uses [scale 2](rootfs/files/etc/xdg/weston/weston.ini) on
DSI-1. The native mode is 1536 × 2048 at 60 Hz with a 768 × 1024 logical
desktop. The boot console uses the 16 × 32 Terminus font.

The service starts seatd and loads Nouveau from `/run/smoke/gpu`.
Only the compositor gets the supplied Mesa library path. A client
started from the shell uses Debian's EGL libraries. Verify both processes
separately when comparing drivers. The Weston log reports its GL renderer
and mode. Exit the demo with Ctrl+C. Stop the compositor with
`systemctl stop smoke-weston`. The next boot starts with the console and
USB management available for diagnosis.

## Native GNOME Shell

GNOME is a separate, on-demand session for the test tablet. The normal
boot still starts USB management and the console. Build the offline
packages in Docker on the Linux server against the same target as the
base image. Use the same package snapshot as the installed system.

```sh
out=$(mktemp -d "$PWD/.smoke/gnome.XXXXXXXX")
git archive HEAD:rootfs | docker buildx build --platform linux/arm/v7 \
    --target gnome --output "type=local,dest=$out" -
(cd "$out" && sha256sum --check SHA256SUMS)
```

For the [Mesa queue](patches/mesa/series), use the [ARM sysroot](BUILD.md#run-the-gk20a-and-mesa-checks)
plus development packages for GLVND, libffi and Wayland, including
`libglvnd-core-dev` and `libwayland-egl-backend-dev`. Use a native
`wayland-scanner` matching the target Wayland version. This build used
Wayland 1.23.1 and wayland-protocols 1.50. Only the protocol XML and
headers came from a newer release. No newer distribution packages
are installed on the tablet to satisfy that build dependency.

```sh
scripts/mesa.sh --desktop
```

Copy the offline packages, the contents of the printed Mesa directory
and [desktop files](rootfs/desktop) to separate locations on the tablet.
As root on the test tablet, set `packages`, `mesa` and `desktop` to those
absolute paths. The following installs the session on the existing Debian
system. It leaves the distribution's Mesa packages in place.

```sh
set -eu
(cd "$packages" && sha256sum --check SHA256SUMS)
(cd "$mesa" && sha256sum --check SHA256SUMS)
apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- \
    --no-install-recommends --no-remove install "$packages"/*.deb
id smoke >/dev/null 2>&1 || useradd -m -s /bin/bash -G render smoke
install -m 0755 "$desktop/smoke-gnome" /usr/local/sbin/
install -m 0644 "$desktop/smoke-gnome.service" /etc/systemd/system/
install -d /opt/smokemainline/mesa/gbm
install -m 0644 "$mesa"/*.so* "$mesa"/50_mesa.json "$mesa"/SHA256SUMS /opt/smokemainline/mesa/
if [ -f "$mesa/revision" ]; then
    install -m 0644 "$mesa/revision" /opt/smokemainline/mesa/
fi
install -m 0644 "$mesa"/gbm/dri_gbm.so /opt/smokemainline/mesa/gbm/
(cd /opt/smokemainline/mesa && sha256sum --check SHA256SUMS)
systemctl daemon-reload
systemctl start smoke-gnome
```

The account has no password login. The GNOME Shell session uses the local
seat, scale 2, touch input and the on-screen keyboard. It runs without a
display manager. The two compositors share tty1. Save work before switching.

```sh
systemctl stop smoke-gnome
systemctl start smoke-weston
```

With a private runtime installed, GNOME requests GLES and explicit KMS
modifiers. On Tegra124, XR24 scanout used `0x0300000000000014`.
To compare a renderer, put a single line such as
`SMOKE_RENDERER=system-gles` in `/run/smoke-gnome.env` and restart the
service. Available values are `system`, `system-gles`, `software`,
`test-gles` (the boot runtime) and `desktop` (the private runtime).
Remove the override and restart to restore normal selection. Check the
libraries of the shell, Xwayland and the client independently. A GLX
application may still use Debian Mesa 25.0.7.

### Pixel and synchronization checks

Use a matching [probe](scripts/mesa-probe.c) compiled on the server.
Set `probe` to its absolute path on the tablet. Confirm that card0 is
the Tegra display device. Run these checks in a separate shell.

```sh
export LD_LIBRARY_PATH=/opt/smokemainline/mesa
export GBM_BACKENDS_PATH="$LD_LIBRARY_PATH/gbm"
export __EGL_VENDOR_LIBRARY_FILENAMES="$LD_LIBRARY_PATH/50_mesa.json"
"$probe" /dev/dri/card0 --buffers
"$probe" /dev/dri/card0 --scissor
"$probe" /dev/dri/card0 --stencil block
```

Expect zero mismatches after copying 2,048 blocks, zero wrong pixels in
a 64 × 64 clipped clear and adjacent red and green stencil samples.
`--stencil linear` is a failing negative control on GK20A. For depth or
stencil, negotiate a supported block-linear buffer or render offscreen.

For direct KMS, stop the compositor before exporting any private library
paths. Run `"$probe" /dev/dri/card0 --sync implicit light`, substituting
`explicit` and `heavy` for the other three variants. Each run displays
240 frames and restores the console. The implicit test samples the EGL
fence without waiting. The explicit test waits before submission. Both
export the kernel writer fence from the scanout dma-buf and check the last
active linear frame after timing ends. Report physical tearing separately.
Restart the compositor from a clean shell when finished.

### Mi Pad results

We used the same Mesa build and probe on both kernels. Each row combines
240 frames with one rendering pass and 240 with five. The counters sample
the writer fence of the actual scanout buffer immediately before the flip
request and again after the page flip event.

| Kernel suffix | EGL wait before submission | Frames | Pending before | Pending after |
| --- | --- | ---: | ---: | ---: |
| `c486775ad866` | No | 480 | 2 | 2 |
| `05582ee257da` with [0019](patches/0019-drm-tegra-prime-reservation.patch) | No | 480 | 2 | 0 |
| `c486775ad866` | Yes | 480 | 0 | 0 |
| `05582ee257da` | Yes | 480 | 0 | 0 |

All eight final frames had the expected 30 white columns. GNOME used
block-linear buffers. Its trace during eight overview transitions on the
patched kernel showed no blocked wait in `drm_atomic_helper_wait_for_fences`.
The direct KMS measurements establish a synchronization issue. Confirm
the effect on gestures separately by watching the panel.

## Recover a dark display

A running compositor and nonzero brightness do not prove that the panel
is showing pixels. Save logs before recovery. To repeat the display power
sequence over SSH while keeping the same boot, run

```sh
systemctl stop smoke-weston smoke-gnome
echo 4 > /sys/class/graphics/fb0/blank
sleep 1
echo 0 > /sys/class/graphics/fb0/blank
systemctl start smoke-weston
```

Record whether the picture returned. This sequence stops the active
Wayland session and affects any clients connected to it.
