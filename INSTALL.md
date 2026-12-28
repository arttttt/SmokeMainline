# SmokeMainline · Debian 13 with GNOME on Xiaomi Mi Pad

This guide covers the first-generation Xiaomi Mi Pad with Tegra K1 (`mocha`).
Use the guide, `SmokeMainline-mocha.zip` and `SHA256SUMS` from the same
[Debian release](https://github.com/arttttt/SmokeMainline/releases).
Look for a tag starting with `debian-`.

> **A full installation erases all internal storage, including photos and
> applications.** Back up your files to a computer. Save a copy of the BKB
> partition, which may contain the factory Wi-Fi and Bluetooth addresses.
> Make sure you can restore the previous system before you continue. This
> guide does not cover returning to Android, and that path is untested.

> **Do not install on a tablet with a Synaptics touchscreen.** Touch does not
> work there, so you cannot finish the initial setup. Do not install on a
> tablet with 3 GB of memory either: Linux has never been started on one.
>
> Audio, cameras and screen rotation do not work on any tablet yet. Tablets
> with Hynix memory are untested and are expected to drain the battery much
> faster in sleep. See [Hardware support](DRIVERS.md) before you erase the
> tablet.

## Before you start

1. Make sure OrangeFox is installed for `mocha`. If you need to install it,
   see [Install OrangeFox](#install-orangefox). Testing uses OrangeFox R12.0
   built on 25 November 2026.
2. Charge the tablet to at least 50%. Keep it connected to power until the
   first boot finishes.
3. Download `SmokeMainline-mocha.zip` from the full release. Compare its
   SHA-256 checksum with the published value. Use
   `sha256sum SmokeMainline-mocha.zip` on Linux or
   `shasum -a 256 SmokeMainline-mocha.zip` on macOS. Stop if they differ.
4. Copy the ZIP to a partitioned microSD card without extracting it, or
   follow [Install without a microSD card](#install-without-a-microsd-card). The
   installer refuses to run from internal storage because it overwrites that
   storage during installation.

## Install Debian from OrangeFox

1. Turn the tablet off. Hold Power and Volume Up until OrangeFox opens.
2. Open **Files**, select **Micro SD** and tap `SmokeMainline-mocha.zip`.
   Check the filename before confirming. You can skip the manual wipe.
3. Swipe to install. The installer checks power, files and partition layout.
   It writes Debian to UDA, expands the filesystem to fill the partition
   and installs the kernel in LNX. It preserves OrangeFox and BKB.
4. When installation succeeds, select **Reboot → System**. OrangeFox may
   report that it cannot find Android. Debian boots from UDA. Skip any
   prompts to install Android add-ons.
5. Wait for GNOME Initial Setup. Choose a language and keyboard layout,
   create your account and set a password. The on-screen keyboard is enabled
   and display scaling is set to 200%.

### Install without a microSD card

Start OrangeFox and connect the tablet to your computer. Leave OrangeFox
on the main screen. This method copies the entire archive to recovery RAM
so the USB connection is no longer needed to read the ZIP during installation.
Use Android SDK Platform Tools and replace `SERIAL` with the serial number
shown by `adb devices -l`. Check that the selected tablet is in recovery.

```sh
adb -s SERIAL shell df -h /tmp
adb -s SERIAL push SmokeMainline-mocha.zip /tmp/SmokeMainline-mocha.zip
adb -s SERIAL shell sha256sum /tmp/SmokeMainline-mocha.zip
```

Stop if there is insufficient space or if the checksum differs from the
published value. **The following command erases userdata** and installs
Debian on the internal eMMC. Wait for OrangeFox to confirm success before
selecting **Reboot → System**.

```sh
adb -s SERIAL shell twrp install /tmp/SmokeMainline-mocha.zip
```

### Firmware and the first boot

Every full ZIP includes TOS with PSCI 0.2 and the signed MIUI V9.2.4.0
bootloader package. No separate firmware download is required. The installer
checks TOS and all six bootloader components, including the backup copies.
It skips writes when the installed images match.

If a bootloader update is required, the tablet applies it on the first
normal boot. **The tablet will restart once more by itself. Keep it on
and connected to power.**

If installation fails, stop and save the OrangeFox log. Leave the other
partitions and partition table intact. Do not flash the bootloader manually.
To return to the previous system, reinstall it and restore your backup.

## Install OrangeFox

Skip this section if you already have OrangeFox. You need an unlocked
bootloader, [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools)
and a verified OrangeFox image for `mocha`.

Turn the tablet off. Hold Power and Volume Down until fastboot appears.
Connect the USB cable and run `fastboot devices -l`. Verify the serial
number and replace `SERIAL` below with that number. Stop on any error.

```sh
fastboot -s SERIAL flash recovery OrangeFox-R12.0-25.11.26.img
fastboot -s SERIAL boot OrangeFox-R12.0-25.11.26.img
```

Once OrangeFox opens, return to [the microSD installation steps](#install-debian-from-orangefox).

## Debian updates

Use APT for Debian applications and security updates.

```sh
sudo apt update
sudo apt upgrade
apt-mark showhold
```

The `smokemainline-kernel` package and all five SmokeMesa packages are on hold.
APT also blocks attempts to replace the graphics stack with local packages.
If an application requires an incompatible Mesa version, save the dependency
error message.

Open **MiPad Manager** and select **Check for updates**. You can update
the kernel, SmokeMesa, System and the manager independently. System
lists the device packages to install, update or remove. The first release
adds USB charging support. Review the list, save your work and connect
power before updating the kernel, graphics stack or System. These updates
restart the tablet. Updating the manager only restarts the app.

**Reinstalling the full ZIP erases your files and user accounts.**

The public kernel disables the UART-D debug console. The public image contains
no SSH server or developer keys.
