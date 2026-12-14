# Building SmokeMainline

Start in a full clone of SmokeMainline on the `patches` branch. A shallow or
single-branch clone may lack the Linux commit recorded in [kernel.lock](kernel.lock).
If the commit is missing, fetch the corresponding release branch with a full
history. For the initial release, use `git fetch origin 7.3`.

## Check the series

Git and Python 3.9 or newer are enough to check the patches.

```sh
./build.sh --check
```

This applies [series](series) in order in a temporary Git index and checks for
`arch/arm/configs/mocha_defconfig`. No source checkout or compiler is required.
A successful check establishes that the patches apply. Compilation and booting
on the tablet require separate validation.

## Build on Linux

Use a case-sensitive filesystem and a path without spaces. Install the
[Linux build prerequisites](https://docs.kernel.org/process/changes.html),
`rsync` and an ARM cross toolchain. The default compiler prefix is
`arm-linux-gnueabihf-`. Set `CROSS_COMPILE` for another prefix or use
`LLVM=1` for LLVM. Set `JOBS` to limit parallelism.

Run `./build.sh` in a terminal for the menu, or choose one action directly.

| Command | Result |
| --- | --- |
| `./build.sh --build --clean` | Start a full build with an empty build cache |
| `./build.sh --build` | Reuse compatible build objects |
| `./build.sh --dtb` | Build only the tablet device tree |
| `./build.sh --check` | Prepare the patched tree without compiling |

Every successful build has its own directory under `output/`. A full build
contains `zImage`, `tegra124-xiaomi-mocha.dtb`, `lib/modules/`, the resolved
`.config` and `build-info.json`. The latter records the Linux and recipe
commits, applied patches, toolchain and output checksums. DTB-only builds
omit the image and modules. Keep the matching modules with the kernel.
For a temporary boot on Mocha, use the test image option below.

The builder owns `.smoke/`. It stages sources there and sends Kbuild output to
a separate object directory. Clean builds clear this cache and keep completed
outputs. Local changes to the recipe are allowed. A dirty build saves a copy
of its inputs alongside the results.

## Diagnose a boot without UART

Press `U` in the menu before selecting a check or a full build. The equivalent
commands for an LLVM build are

```sh
./build.sh --check --usb-console
LLVM=1 ./build.sh --build --usb-console
```

The option applies [the USB console patch](patches/optional/usb-console.patch)
after the normal series. This changes the source tree ID and the kernel release.
To reproduce the build, use the same flag with `--ref`. The selection is recorded
in `build-info.json`. A DTB-only build cannot enable the console.

The debug kernel sends messages to the tablet display (`tty0`), CDC ACM
(`ttyGS0`) and UARTD. Screen output depends on the Tegra DRM driver, the DSI
panel and the backlight. Use `fbcon=font:TER16x32` for larger text.

On macOS, look for a new `/dev/cu.usbmodem*` port on the
tablet's USB connection. Output starts once the controller and gadget are
running. Early messages may be lost. With `--usb-console` alone the port
provides kernel logs. The test image also runs a USB command handler.
The gadget occupies the controller, so use a normal build for ConfigFS or ADB.

Both configurations reserve space for four 64 KiB crash records and a 512 KiB
console log. After a crash, check the first compatible system or recovery that
boots after a warm reset. Copy `dmesg-ramoops-*` and `console-ramoops-*` from
`/sys/fs/pstore/` before entering fastboot again. A power cycle or a bootloader
pass can destroy the records. The logs are plain text and may contain private
information.

## Package a test image for fastboot

Use the Mocha device tree's Python `prebuilt/mkbootimg` with legacy `--dt`
support and a trusted, statically linked ARMv7 BusyBox with `ash`, `mount`,
`sleep`, `stty`, `dmesg`, `tail` and `grep`. Set both paths outside the
checkout. The build records their
SHA-256 hashes. The BusyBox binary becomes part of the test image.

```sh
export MKBOOTIMG=/absolute/path/to/device/xiaomi/mocha/prebuilt/mkbootimg
export BUSYBOX=/absolute/path/to/armv7/busybox
./build.sh --check --boot-img
LLVM=1 ./build.sh --build --boot-img
```

Menu option **6** runs the second action using the selected toolchain.
`--boot-img` includes the debug consoles. The check validates the inputs
and applies the patches. Only a full build generates `initramfs.cpio.gz`
and `boot-test.img`. No step accesses a tablet.

The kernel's `gen_init_cpio` packages [the diagnostic init](scripts/init).
It mounts devtmpfs, proc and sysfs, leaves the Android partitions alone
and writes uptime to the kernel log every five seconds. The boot arguments
select the 16×32 console font, disable screen blanking and request a reboot
ten seconds after a kernel panic.

The v0 image contains a standalone zImage, the initramfs and a separate
Mocha DTB, each aligned to 2048 bytes. The bootloader reads the DT size at
offset 40. Passing `--dtb` can silently omit the tree. Before publishing
outputs the builder checks the header, payloads, legacy image ID and 20 MiB
size limit.

For a one-time test, verify the copied image against `build-info.json`.
Identify the target again in fastboot mode and set `FASTBOOT_SERIAL` to
that device's serial on the host. The test image has no Android userspace.

```sh
fastboot devices -l
fastboot -s "${FASTBOOT_SERIAL:?}" boot boot-test.img
```

## Control a running test image over USB

After `/init` starts, set `SMOKE_PORT` to the ACM port on the same physical
USB connection. Close any other reader of that port. The client needs
Python 3 on macOS or Linux. Run one command at a time.

If the USB controller stays in the `powered` state for two seconds at
startup, the init reconnects the gadget once. This leaves the kernel
running and skips a port that has already enumerated.

```sh
python3 scripts/control.py --port "${SMOKE_PORT:?}" --serial "${FASTBOOT_SERIAL:?}" ping
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" status
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" log
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" fastboot
```

`ping` returns `pong`. `status` reports the kernel, online CPUs, uptime and
available display and USB state. `log` requests the last 64 kernel messages
with some private fields filtered. Review logs before sharing them.
`fastboot` acknowledges the request before restarting. Wait for the same
serial in `fastboot devices -l` before sending another image.

The client exits with an error on rejection or timeout. The serial check
prevents accidental commands to a different tablet. It provides no
authentication. Connect only to a trusted host. The test init accepts
these four commands and runs no interactive shell. If boot stalls before
`/init` or USB enumeration, use UART for logs and the hardware buttons to
return to fastboot.

## Capture a boot log after a watchdog reset

Select **7** or use the same tool paths as for the test image above.

```sh
./build.sh --check --boot-watchdog
LLVM=1 ./build.sh --build --boot-watchdog
```

This mode includes `--boot-img` and applies the [early watchdog
patch](patches/optional/boot-watchdog.patch) only for this build. The test
image requests a 60-second Tegra watchdog in `tegra_init_early()`, before
secondary CPUs start. It disables automatic watchdog keepalives and adds
`initcall_debug ignore_loglevel` to show driver initialization. This mode
increases the ARM command line limit to 2048 bytes so the bootloader
arguments leave room for the built-in console settings.

The test init leaves the watchdog alone. **Even a successful boot resets the
tablet.** Use this image only for a temporary `fastboot boot`. Flashing
it could put the device in a reboot loop.

Leave the tablet connected and wait for the installed OS to start. A hard
reset can erase the log. On Android, copy the records as soon as ADB is
available. Use the serial of the target tablet and a new local directory.

```sh
adb -s "${ANDROID_SERIAL:?}" shell ls /sys/fs/pstore
adb -s "$ANDROID_SERIAL" pull /sys/fs/pstore ./pstore-after-test
adb -s "$ANDROID_SERIAL" shell dmesg | grep -i 'reset source'
```

Look for `Mocha boot watchdog armed`, the kernel release and the last
completed initcall in `console-ramoops*`. A watchdog reset can leave just
the console log. There may be no panic record. The timer cannot cover
failures before it is armed. The console starts recording later, when
ramoops registers and replays the kernel log. A reset before that point
can leave no evidence of the test kernel in pstore.

## Revisit a build

A commit on `patches` pins the exact Linux commit, the build scripts and the
ordered series. If a revision is worth naming, a project tag can point to it.
Use the recipe commit recorded in `build-info.json` or a trusted tag.

```sh
./build.sh --check --ref 248edae81950
```

Use `--build --clean` in place of `--check` to rebuild that revision.
The selected revision supplies the executable build scripts, so only use refs
you trust. Neither command moves your checkout. The toolchain and environment
can still affect the binary output.

## Try another release

Fetch and verify the upstream release tag separately. Use a local release tag
to try a different base without editing `kernel.lock`.

```sh
./build.sh --check --kernel v7.3.9
```

Replace the example tag with the release under test. The `--kernel` option
overrides the lock for one run and cannot be combined with `--ref`.
When adopting an update, record its tag and **commit** SHA in `kernel.lock`
along with any adjusted patches. Keep the original commit reachable through
the project's Linux release branches.

## Automation

With `CI=true`, the builder uses the committed recipe at HEAD unless a
different trusted revision is specified. Without a terminal, and in CI,
an explicit action is required. Pass flags even when an agent has a terminal.

Each action writes one JSON result to standard output. Logs go to standard
error. The result includes `source_tree` for comparing source contents and
`output` for successful builds.

| Exit | Meaning |
| --- | --- |
| 0 | Requested action succeeded |
| 2 | Invalid or missing arguments |
| 3 | Missing or invalid recipe, base or inputs |
| 4 | Patch failure or missing tablet configuration |
| 5 | Build or output staging failure |

Run `python3 -B -m unittest discover -s tests -v` for the workflow tests.
They use a small Git fixture and a stand-in for Kbuild.
