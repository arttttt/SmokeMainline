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

Keep each feature in its own directory under [patches/](patches/).
Each series starts at `0001`. To add a patch, increment the highest number
in that directory only. Keep the numbers of existing patches when a gap
opens. Refer to a patch by its full path or by series and local number,
for example `display-ptsa/0001`.

The root [series](series) file sets the application order across features.
List each path after its dependencies and separate feature blocks with a
blank line. The builder reads the file in order without sorting the names.
For a new feature, add a directory and a corresponding block. Commit the
patches and `series` together.

Run `./build.sh --check` and also `./build.sh --check --usb-console` when changing the defconfig.

Keep device support and driver fixes in the default series.
`patches/public/` holds the public build's UART override. Put only
diagnostics in `patches/optional/`. For a one-off GART trace, append
`patches/optional/l2-stats.patch` to `series` on a temporary Git branch.
Commit the selection, build that revision with the usual Debian command
and read `/sys/module/nouveau/parameters/l2_stats` before and after the
workload. Counts are global. A handoff can itself cause a move. Keep
the counter patch out of the default series and delete the test branch
once the results and any fixes are in Git.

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

A successful build gets a directory under `output/` and replaces the previous
full or DTB-only one. Copy a result elsewhere to keep it. A full build
contains `zImage`, `tegra124-xiaomi-mocha.dtb`, `lib/modules/`, the resolved
`.config` and `build-info.json`. The latter records the Linux and recipe
commits, applied patches, toolchain and output checksums. DTB-only builds
omit the image and modules. Keep the matching modules with the kernel.
For a temporary boot on Mocha, use the test image option below.

The builder owns `.smoke/`. It stages sources there and sends Kbuild output to
a separate object directory. Clean builds clear this cache. A failed build
leaves the previous result in place. Local changes to the recipe are allowed. A dirty build saves a copy
of its inputs alongside the results.

## Boot Debian from eMMC

Follow the [Debian guide](DEBIAN.md) for the Docker rootfs, menu option
**9** (`--boot-debian`), SSH over USB and hardware-accelerated Weston.
The console font is included in the standard series. This mode leaves
the USB controller available for Ethernet.

On a provisioned development tablet, use the [k0 development workflow](Documentation/k0.md#local-development)
to deploy this build from Debian and select a saved kernel over SSH.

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
`sleep`, `stty`, `dmesg`, `tail`, `grep`, `readlink`, `true` and `timeout`.
GPU images also use `insmod` and `tr`. Set both paths outside the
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

```sh
python3 scripts/control.py --port "${SMOKE_PORT:?}" --serial "${FASTBOOT_SERIAL:?}" ping
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" status
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" log
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" fastboot
```

`ping` returns `pong`. `status` reports the kernel, online CPUs, uptime and
USB state. When available, it also shows framebuffer size, connector status,
output enablement and backlight settings. Check the screen as well. A connected
DSI panel can still be dark. `log` requests the last 64 kernel messages
with some private fields filtered. Review logs before sharing them.
`fastboot` acknowledges the request before restarting. Wait for the same
serial in `fastboot devices -l` before sending another image.

The client exits with an error on rejection or timeout. The serial check
prevents accidental commands to a different tablet. It provides no
authentication. Connect only to a trusted host. The test init accepts
only the listed commands and runs no interactive shell. If boot stalls before
`/init` or USB enumeration, use UART for logs and the hardware buttons to
return to fastboot.

## Run the GK20A and Mesa checks

The tablet ran both the offscreen pixel checks and the animated demo on
Linux 7.3.9. The demo uses a temporary image and replaces the text console
until stopped. All modes use the same [GK20A device tree](patches/gk20a-power/0002-arm-tegra-mocha-gk20a.patch)
settings. Full builds include Nouveau as a module.

The [FUSE clock](patches/gk20a-fuse/0001-arm-tegra124-gpu-fuse-clock.patch) stays
[enabled while Nouveau is bound](patches/gk20a-fuse/0002-drm-nouveau-tegra-fuse-clock.patch).
The [GPU supply patch](patches/gk20a-power/0001-arm-tegra-mocha-gpu-supply.patch)
requests SMPS45 at boot and allows 600 µs to settle on each enable. Linux
can still turn the unused supply off about 30 seconds after late init.
Nouveau [turns it off in LP0](patches/gk20a-sleep-power/0007-drm-nouveau-gk20a-lp0-supply.patch)
and keeps it on in LP1 and suspend to idle.
The [channel progress patch](patches/nouveau-channel-sync/0001-drm-nouveau-coherent-channel-progress.patch)
requests coherent storage for the word the CPU polls as the GPU consumes
commands.

Menu option **8** or `--boot-gpu` uses the same kernel sources, configuration
and DTB as `--boot-img`. It adds diagnostics to the initramfs, including the
Nouveau module, its dependencies from `modules.dep` and eight files from
`linux-firmware`. Set `GK20A_FIRMWARE` to override
`/lib/firmware/nvidia/gk20a`. The builder runs `zstd` for compressed files.
The init does not load Nouveau until the host requests it.

```sh
LLVM=1 ./build.sh --build --boot-gpu
```

For the optional GLES test, check out
[SmokeMesa](https://github.com/arttttt/SmokeMesa/tree/patches) next to
SmokeMainline on the Linux build host. Set `SMOKE_MESA` if it lives elsewhere.
Follow the [armhf build prerequisites](https://github.com/arttttt/SmokeMesa/blob/patches/README.md#build-for-debian-armhf).
The [wrapper](scripts/mesa.sh) supplies the kernel checkout containing the
diagnostic clients. SmokeMesa builds its committed [patch series](https://github.com/arttttt/SmokeMesa/blob/patches/series)
for both the initramfs and [Debian](DEBIAN.md#native-gnome-shell).

```sh
export ARM_SYSROOT="$PWD/../SmokeMesa/.smoke/armhf-deb"
JOBS=8 scripts/mesa.sh
# Set MESA_RUNTIME to the runtime directory printed by SmokeMesa.
export MESA_RUNTIME=/path/to/runtime
LLVM=1 ./build.sh --build --boot-gpu
```

The boot runtime stays in the initramfs. The builder records the input
hashes in `build-info.json`. Unset `MESA_RUNTIME` for kernel-only diagnostics.
Use `scripts/mesa.sh --desktop` for a standalone Wayland build.

After a temporary boot, use the USB client from the previous section.

| Command | What it checks |
| --- | --- |
| `status` | Lists the DRM nodes and their platform drivers. Check `gpu.supply.state`, `gpu.supply.microvolts` and `gpu.supply.num_users` before and after loading Nouveau. |
| `gpu` | Loads Nouveau and checks for its render node. |
| `gpu-trace` | Requests verbose Nouveau tracing on first load. |
| `gpu-stages` | Requests the same trace with per-entry TOP messages suppressed. |
| `mesa` | Uses the Nouveau render node and an offscreen framebuffer. |
| `mesa-display` | Uses the Tegra DRM card, a GBM window, EGL swap and front-buffer acquisition. |
| `mesa-show` | Starts a live GLES scene on the active DSI output. Returns after KMS confirms the first flip. |
| `mesa-info` | Reports completed flips, FPS, CRTC and buffer IDs, elapsed time, the longest interval between flips and the count of intervals of at least 100 ms. |
| `mesa-stop` | Returns to the original console framebuffer. |
| `panel-light` | Saves the initial brightness and raises it to at least a third of the maximum. Can run during the scene. |
| `panel-restore` | Restores the saved brightness and clears the saved level. |
| `panel-cycle` | With the scene stopped, blanks fb0 for one second and unblanks it at the same requested level. Reports the backlight before, during and after blanking. |
| `panel-wake` | Runs `panel-cycle` followed by `panel-light`. |

Choose **one** load command on a fresh boot. Continue only after Nouveau
registers a render node. To see the animation on the tablet, run

```sh
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" gpu
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" mesa-show
python3 scripts/control.py --port "$SMOKE_PORT" --serial "$FASTBOOT_SERIAL" mesa-info
```

The [live scene](scripts/mesa-show.c) draws a rotating knot, a frame counter
and FPS. It targets 30 FPS to limit load, ends after 15 minutes and can be
stopped early with `mesa-stop`. Each flip waits for its KMS event before
recycling the previous buffer. The program checks the active framebuffer
once per second. Inspect both halves of the panel for visual defects.
Use `span_ms`, `max_gap_ms` and `gaps_ge_100ms` to distinguish a stalled
render loop from a dark panel with ongoing flips. KMS events alone cannot
confirm a visible image. For the latter, run `mesa-stop`, `panel-cycle`,
then `mesa-show`. Use `panel-light` and `panel-restore` separately to
isolate the effect of brightness.

In register mode the [LP855x driver](patches/lp855x-backlight/0001-backlight-lp855x-register-readback.patch)
reads the brightness register over I²C. A nonzero value records the controller
setting. Check the actual light output on the panel. The GPU regulator can similarly retain a
voltage setting while disabled. Read its state and user count together.

The two [pixel checks](scripts/mesa-probe.c), `mesa` and `mesa-display`,
leave the currently displayed image in place. They clear a 64 × 64 target
red, draw a green triangle and read the corner and center pixels. Expect
`edge=255,0,0 center=0,255,0` and `result=pass`. Both use `glFinish`.
The live scene uses KMS page flips without an explicit `glFinish`.

### Check the GK20A cold voltage floor

Run `python3 -B tests/test_gk20a_cold.py "$kernel"` on the applied Linux
tree to exercise the voltage code with simulated sensors, clocks and
regulator I/O. For hardware measurements use the same tablet and the
matching Nouveau module for each kernel.

1. With the original kernel and then the patched kernel above 16 °C,
   record the GPU voltage at each devfreq rate. Find `57000000.gpu` under
   `/sys/class/devfreq`, the `gpu-thermal` zone by its `type` under
   `/sys/class/thermal` and the `vdd_gpu` regulator by its `name` under
   `/sys/class/regulator`. This is SMPS45. CORE is a separate supply.
2. Save the GPU's `power/control` and the devfreq limits. Set the GPU
   device's `power/control` to `on`. For each rate in `available_frequencies`,
   set `min_freq` and `max_freq` to that rate. Raise the upper limit first
   when stepping up and lower the minimum first when stepping down.
   After settling, log `cur_freq`, zone `temp`, regulator `state`,
   `num_users` and `microvolts`. Compare active samples at matching rates.
   Expect the same warm voltages after the sensor reports fresh conversions.
3. In a disposable build only, raise `GK20A_COLD_MC` in
   `nvkm/subdev/volt/gk20a.c` slightly above the observed idle temperature
   in millicelsius. Leave the hysteresis and thermal trips unchanged.
   Below the threshold expect at least 950000 µV and preserve any higher
   voltage. At a fixed low rate, warm the tablet under normal load and
   let it cool again. The floor releases 1000 m°C above the threshold and
   returns below it. A constant raw sensor code for one second or a failed
   sample also restores the floor.
4. Restore the limits and allow runtime PM with `auto`. Check for
   `runtime_status=suspended` after idle, then wake the GPU with a pixel
   check and repeat the low-rate measurement. Restore the original power
   setting and return to the normal build.

## Recover from a test kernel hang

In regular `--boot-img` and `--boot-gpu` images, the
[keepalive process](scripts/keepalive.c) starts after devtmpfs is mounted.
It opens `/dev/watchdog0`, requests 30 seconds and pings every 5 seconds
independently of USB and the demo. Check `watchdog.state`, `watchdog.timeout`,
`watchdog.timeleft` and `watchdog.keepalive` in `status`.

If the kernel can no longer schedule the process, the hardware should
restart the tablet about 30 seconds after the last ping. Expect the
normal boot path. A stuck app or disconnected cable can leave the timer
serviced. For a stall before init, use the separate early reset mode below.

## Sample touchscreen coordinates

With a test image running, send `touch` using the same USB client. Tap the
four corners clockwise from the top left, then the center. Lift the finger
after each contact. The helper reads five single-finger positions from a
touchscreen evdev node within 60 seconds. It never writes controller settings.
Other commands wait for the sample to finish.

## Capture a boot log after a watchdog reset

Select **7** or use the same tool paths as for the test image above.

```sh
./build.sh --check --boot-watchdog
LLVM=1 ./build.sh --build --boot-watchdog
```

This mode includes `--boot-img` and applies the [early watchdog
patch](patches/optional/boot-watchdog.patch) only for this build. The test
image requests a 60-second Tegra watchdog in `tegra_init_early()`, before
secondary CPUs start. The explicit `tegra_boot_watchdog=60` parameter
requires an enabled Tegra124 timer that matches the watchdog driver and
the static timer mapping. Only that device inherits the armed counter.
This image disables automatic watchdog keepalives and adds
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

Look for `Tegra boot watchdog armed`, the kernel release and the last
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
./build.sh --check --kernel v7.3.11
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

### Mocha CORE voltage

After changing CORE votes or memory timings, check the compiled board tree
with `fdtget` and `fdtput` from the device-tree-compiler tools. Use the DTB
from the specific build being tested.

```sh
dtb="output/<build>/tegra124-xiaomi-mocha.dtb"
python3 -B tests/test_core_dvfs.py "$dtb"
python3 -B tests/test_core_profile.py "$dtb" 950000 1150000
python3 -B tests/test_lp_opps.py "$dtb"
```

The first test selects the speedo 0 EMC rows and matches each clock, MC and EMC
timing by RAM code and rate. The reference minima are from the normal and
derated Mocha 2 GiB tables in R24.1 `board-ardbeg-memory.c`. The driver in
`drivers/platform/tegra/mc/tegra12_emc.c` replaces its generic frequency
ladder with these values in `adjust_emc_dvfs_table()`. A table match does
not establish the electrical settling time of SMPS7.

The Mocha DT uses shared CORE votes on Tegra124 A01, SKU 0x27, SoC
speedo ID 0, process 0 or 1. Both supported 2 GiB memory profiles use
the same voltage floors. RAM code 0 selects Hynix and 3 selects Samsung.
Each profile retains its own EMC timings. Unknown profiles keep the
nominal reservation. Recheck the process 0 limits before enabling new
clients or raising their clocks.

Use the kernel and DTB from the same build. With this kernel, an older
CORE domain without `nvidia,cold-opp` keeps the rail at 1150 mV. Only one
warm Mocha with Samsung RAM (process 1) was tested at the new minimum.

Once the boot clients are ready, the highest active request sets the CORE
target within 950–1150 mV. EMC at 792 and 924 MHz needs 980 and 1010 mV,
respectively. Active SDIO needs 1100 mV. Fast eMMC, the removable slot,
suspend preparation and orderly handoff require 1150 mV. A boot that
inherits a lower selector within the supported window restores nominal
and holds it for that boot. A failed read or an out-of-range selector
blocks dependent clients until recovery.

Mocha sets `nvidia,voltage-hold-ms` in the PMC `core-domain` to 30 ms
(range 1–100 ms). Without this property reductions are immediate.
The first drop in demand starts the hold on the confirmed request.
Further reductions share that deadline. At expiry the driver checks
current demand and the thermal floor. Increases remain synchronous.
Suspend preparation, handoff and recovery discard pending reductions.
After resume or recovery, the first new request applies immediately.
No hold applies while `confirmed_min_uv` is zero.

The driver requests 950 mV when the TMP451 remote diode reads 20 °C or
less, or when samples are missing, invalid or expired. Releasing this
request at or above 21 °C requires a verified fresh conversion. The
TMP451 has no way to confirm a new conversion from an unchanged remote
result in continuous mode. Checked reads report a diagnostic temperature with
`-ESTALE`, keeping the cold request active even if the board floor is
lowered. Operation below 950 mV also needs a verified limit on the
voltage difference from the fixed 950 mV RTC rail. The active display
and the 408 MHz LP cluster each require at least 850 mV.

The LP test checks the parent clock, process mask and CORE vote for each
row of `opp-table-lp`. The current cluster code still reserves 850 mV
for the entire trip to LP and back. Only the 408 MHz PLLP row is enabled.
The 102 MHz PLLP_OUT4 clock is reserved for handover.

| SoC process | PLLX/2 candidates in MHz | Corresponding CORE levels in mV |
| --- | --- | --- |
| 0 | 312, 660, 804 | 800, 900, 950 |
| 1 | 312, 696, 828 | 800, 900, 950 |

The candidates use the original R24.1 `cpu_lp` limits. Linux selects
process 0 through speedo value 2100, including 2061–2100 where R24.1
selects process 1. With a 12 MHz reference, the selected rates keep
the PLLX VCO at or above 1.2 GHz. The 528 and 564 MHz limits would
give 1056 and 1128 MHz respectively with the current clock driver.
All PLLX rows stay disabled pending clock and thermal tests. Run
`python3 -B tests/test_core_consumers.py "$kernel"` against the patched
kernel tree to check that OPP rows add no pending boot clients.

For 500 ms after TMP451 resume, checked reads for CORE return
`-EAGAIN` after the configuration and rate checks pass. To test signal
loss and recovery with simulated I/O, run
`python3 -B tests/test_core_tmp451.py "$kernel"` with `kernel` set to
the patched Linux source directory.

SMPS7 uses a 10 mV maximum step and a 1000 µs settling interval per
write, both supplied by the DT. A full rise from 950 to 1150 mV takes
20 steps, with 20 ms of programmed waits alone. With synchronous
reductions and no hold, the median time from the first SMPS7 write
to SDMMC4 clock enable was 10.69 ms at a 1100 mV floor and 43.57 ms
at a 950 mV floor (five rises per profile on the same board).
Energy savings remain unmeasured.

Readback checks the selector. It cannot measure the physical rail.
Unexpected resets can bypass Linux handoff. Firmware must qualify the
rail before selecting fast storage clocks.

To verify a build, check the CORE claim and active range in the kernel
log. Trace SMPS7 writes and reads alongside SDMMC4 clock enables and
requests. Check the return to nominal before suspend and the first
storage access after resume. Run the tegra-core-supply KUnit suite for
negative cases, including interrupted upward and downward transitions.
