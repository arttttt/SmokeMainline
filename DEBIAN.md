# Debian on Mi Pad

See the [installation guide](INSTALL.md) for the GNOME image. The instructions below describe the USB development system unless explicitly marked public.

Use the `patches` branch. The tablet boots from eMMC and exposes SSH over
USB Ethernet. The kernel, DTB, GPU modules and firmware travel together
in `boot-test.img`. SmokeMesa lives in Debian. You can test another kernel with
`fastboot boot` while keeping the installed Debian system.

On the USB development image, press Power briefly to suspend the tablet.
Press it again to wake it. The [logind configuration](rootfs/files/etc/systemd/logind.conf.d/60-smoke-wake-key.conf)
handles short presses in the console and standalone GNOME Shell.
It leaves the sleep mode and idle policy unchanged. The public image
uses the GNOME session's power policy.

## Build on the Linux server

Run from the repository root with Docker Buildx and ARMv7 binfmt support.
Commit any recipe changes first. Docker uses the `rootfs` tree at `HEAD`.
It builds Debian 13 armhf, creates ext4, converts it to Android sparse
format and verifies the decoded filesystem. No host chroot is needed.

```sh
# Use the directory printed by SmokeMesa's scripts/pack-debian.sh.
export SMOKE_MESA_DEBS=/absolute/path/to/packages.XXXXXXXX
rootfs=$(./scripts/rootfs.sh)
(cd "$rootfs" && sha256sum --check SHA256SUMS)
```

The output includes `debian-armhf.img`, `packages.tsv`, `recipe-commit` and
`SHA256SUMS`. The filesystem defaults to 2048 MiB. To change it, set
`ROOTFS_MIB` before building. It must fit the tablet's userdata partition.
Build the [SmokeMesa armhf packages](https://github.com/arttttt/SmokeMesa/blob/patches/README.md#build-for-debian-armhf)
first. BuildKit mounts the package directory during installation. APT
installs the five local packages alongside Weston and its dependencies.
The build checks their source package and the installed driver revision.
The .deb archives stay outside the image. The remaining packages follow
the Debian repositories at build time.

Follow the [boot image instructions](BUILD.md#package-a-test-image-for-fastboot)
for `MKBOOTIMG` and `BUSYBOX`. The init also needs BusyBox `cp`, `mkdir`,
`blockdev`, `umount` and `switch_root`. Follow the [GPU instructions](BUILD.md#run-the-gk20a-and-mesa-checks)
for the firmware. Debian loads Mesa from its root filesystem.
Provide one Ed25519 **public** key to
the server. Keep the private key on the workstation.

```sh
export SMOKE_SSH_KEY="$PWD/.smoke/debian/host.pub"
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
Weston, GNOME and their clients use the system installation of SmokeMesa.
Check the installed revision in `/usr/share/smokemesa/revision`.
The Weston log reports its GL renderer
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
    --build-context "smokemesa=$SMOKE_MESA_DEBS" \
    --target gnome --output "type=local,dest=$out" -
(cd "$out" && sha256sum --check SHA256SUMS)
```

Copy the offline packages and [desktop files](rootfs/desktop) to the tablet.
As root, set `packages` and `desktop` to those absolute paths. On an existing
installation, upgrade the five packages together as described in the
[SmokeMesa guide](https://github.com/arttttt/SmokeMesa/blob/patches/README.md#build-for-debian-armhf)
before starting the session.

```sh
set -eu
(cd "$packages" && sha256sum --check SHA256SUMS)
apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- \
    --no-install-recommends --no-remove install "$packages"/*.deb
id smoke >/dev/null 2>&1 || useradd -m -s /bin/bash -G render smoke
install -m 0755 "$desktop/smoke-gnome" /usr/local/sbin/
install -m 0644 "$desktop/smoke-gnome.service" /etc/systemd/system/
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

GNOME requests GLES and explicit KMS modifiers by default. On Tegra124,
XR24 scanout used `0x0300000000000014`. For diagnostics, set
`SMOKE_RENDERER=system` or `SMOKE_RENDERER=software` in
`/run/smoke-gnome.env` and restart the service. Remove the override to
restore `system-gles`. The library search paths stay unchanged in all modes.

### Pixel and synchronization checks

Use a matching [probe](scripts/mesa-probe.c) compiled on the server.
Set `probe` to its absolute path on the tablet. Confirm that card0 is
the Tegra display device. Run these checks in a separate shell.

```sh
"$probe" /dev/dri/card0 --buffers
"$probe" /dev/dri/card0 --scissor
"$probe" /dev/dri/card0 --stencil block
```

Expect zero mismatches after copying 2,048 blocks, zero wrong pixels in
a 64 × 64 clipped clear and adjacent red and green stencil samples.
`--stencil linear` is a failing negative control on GK20A. For depth or
stencil, negotiate a supported block-linear buffer or render offscreen.

For direct KMS, stop the compositor first. Run `"$probe" /dev/dri/card0 --sync implicit light`, substituting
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
| `05582ee257da` with [PRIME reservation sharing](patches/prime-import/0001-drm-tegra-prime-reservation.patch) | No | 480 | 2 | 0 |
| `c486775ad866` | Yes | 480 | 0 | 0 |
| `05582ee257da` | Yes | 480 | 0 | 0 |

All eight final frames had the expected 30 white columns. GNOME used
block-linear buffers. Its trace during eight overview transitions on the
patched kernel showed no blocked wait in `drm_atomic_helper_wait_for_fences`.
The direct KMS measurements establish a synchronization issue. Confirm
the effect on gestures separately by watching the panel.

## Estimated battery drain

These hourly estimates assume the average drain from each short test
stays constant. The BQ27520 estimated this tablet's full charge capacity
at **4,812 mAh**.

| Mode | Measurement | Estimated use in one hour | Share of full charge |
| --- | --- | ---: | ---: |
| LP0 (deep sleep) | 6 mAh in 360.77 s | 60 mAh | 1.2% |
| Suspend to idle (`s2idle`) | 6 mAh in 120.35 s | 180 mAh | 3.7% |
| GNOME idle, screen on | 514 mA average over 60 s | 514 mAh | 10.7% |

The [development build](https://github.com/arttttt/SmokeMainline/commit/897e9190ac8a5c4081d5c58a4f8bb19dd8019f37)
ran `7.3.9-smoke-4e7bb538485f` from eMMC with UART logging enabled.
USB was disconnected. The battery was at 53% and about 30 °C. Bluetooth
was on. Wi-Fi was enabled but disconnected. Screen brightness was 12/255
while awake.

For each sleep mode, we used one complete cycle. We read `charge_now`
just before requesting suspend and immediately after waking, so the
estimate includes both transitions. A single gauge step (1 mAh) changes
the hourly estimate by about 10 mAh for LP0 or 30 mAh for `s2idle`.
For GNOME, we averaged INA231 current samples taken once a second.

To repeat the calculation, multiply the charge used in mAh by 3,600 and
divide by elapsed seconds. Divide the unrounded hourly estimate by
`charge_full` in mAh and multiply by 100 for the percentage. Both Linux
charge readings use µAh, so divide by 1,000 to convert to mAh.
Longer runs are needed to estimate overnight drain.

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

## Build a public GNOME candidate

Build on the Linux server inside Docker. Use the same MKBOOTIMG,
BUSYBOX, GK20A firmware and SMOKE_MESA_DEBS inputs as above.

The [Mi Pad radio files](rootfs/firmware/mocha/) ship with the recipe.
Both Debian boot modes load `bcm4350.hcd` from the initramfs. The public
rootfs installs `nvram.txt` for [conn_init](rootfs/public/conn_init) and
uses the matching SDIO firmware and CLM from Debian's `firmware-brcm80211`.
The build checks the files against `SHA256SUMS`. Check distribution
permissions before sharing device files.

```sh
unset SMOKE_SSH_KEY
LLVM=1 ./build.sh --build --boot-debian
./scripts/release.sh /absolute/path/to/the/output/directory
```

The last command takes the output directory from the build summary.
It verifies the boot and module inputs, reads the committed recipe,
builds GNOME in Docker and checks the sparse ext4 round trip. For the final
ZIP, install `simg2img` on the build host (Debian package
`android-sdk-libsparse-utils`). The packer expands the checked sparse image
beside the build and splits it into compressed 64 MiB pieces for OrangeFox.
It removes the temporary ext4 file when packaging finishes.

The candidate directory contains `SmokeMainline-mocha.zip`, the two images,
package list, revisions, installation guide and checksums. The full ZIP
always includes both [mocha firmware files](installer/firmware/). The
[installer](installer/update-binary) follows the
[Android full OTA procedure](https://github.com/arttttt/android_device_xiaomi_mocha/blob/760d6b1b8c37311f8ad09a6def6356b19346aaa4/releasetools/releasetools.py).
It compares TOS separately and checks EBT, RBL, NVC, RMB, WB0 and DFI.
Any bootloader difference stages the original signed blob in USP for the
next normal boot. Kernel, Mesa and app updates exclude both firmware files.
The build never uploads or flashes the candidate.

### Package maintenance

MiPad Manager uses C++17, GTK 4 and libadwaita. Both English and Russian
live in [gettext catalogs](rootfs/apps/mipad-manager/po/). The build
checks each catalog against the message IDs in the source. The
background service watches the three component manifests without polling
the hardware sensors. GNOME shows the indicator through AppIndicator.

Run `python3 check-messages.py` from `rootfs/apps/mipad-manager` with
GNU gettext installed. This check also runs when building the package.
Use symbolic IDs such as `action.check`. The checker rejects literal
text in registered UI arguments. Register any new UI helper and its
visible argument positions in `VISIBLE` when adding one.

Use the [release guide](PUBLISHING.md) to prepare, inspect and publish a
signed kernel, graphics, system package or manager update. Each component has its
own calendar tag and update manifest. The same tool can also build a
complete installer. Building a local candidate above never publishes it.

APT pins Debian Mesa and generic kernel replacements below zero.
Holds protect the installed five SmokeMesa binaries and
`smokemainline-kernel`. A pre-install hook checks the actual package
archives, including explicit local files. This is a guard against
unintentional replacement. An administrator with root access can still
use dpkg directly or change the policy.

For a coordinated update, build and test a new pair using the intended
SmokeMesa directory and the modules from the same boot build. On a
development tablet only, stage the verified local packages, keep the old
boot image and modules available for rollback, update the local packages
together with dpkg, restore the six holds, and test the matched kernel
temporarily before replacing boot. The public installation guide only
describes fresh installs. Do not use a userdata flash as an in-place update.
