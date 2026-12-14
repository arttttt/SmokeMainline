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

## Recover a dark display

A running compositor and nonzero brightness do not prove that the panel
is showing pixels. Save logs before recovery. To repeat the display power
sequence over SSH while keeping the same boot, run

```sh
systemctl stop smoke-weston
echo 4 > /sys/class/graphics/fb0/blank
sleep 1
echo 0 > /sys/class/graphics/fb0/blank
systemctl start smoke-weston
```

Record whether the picture returned. This sequence stops the active
Wayland session and affects any clients connected to it.
