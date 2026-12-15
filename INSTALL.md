# SmokeMainline · Debian 13 with GNOME on Xiaomi Mi Pad

This guide covers the first-generation Xiaomi Mi Pad with Tegra K1 (`mocha`).
Use both images from the same release. The `boot.img` file contains the
kernel, device tree and Bluetooth firmware. The `debian-armhf.img` file
contains Debian and the matching kernel modules.

> **A fresh installation erases all of userdata, including photos, applications
> and system files.** Back up your files to a computer. Prepare a working
> recovery package for the previous system and make sure you can enter
> fastboot using the tablet buttons. Back up the BKB partition, which may
> contain the factory Wi-Fi and Bluetooth addresses.

## Before you start

You need an unlocked bootloader that supports `fastboot boot` and Android
sparse images, a reliable USB cable and
[Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools).
Charge the tablet first. Under load it may draw more power than a computer's
USB port can supply.

Open a terminal in the extracted release directory. On Linux, run

```sh
sha256sum -c SHA256SUMS
```

On macOS, run

```sh
shasum -a 256 -c SHA256SUMS
```

Continue only if every file reports `OK`. If a checksum fails, download the
release again from a trusted source.

## Install and test the first boot

1. Turn the Mi Pad off. Hold Power and Volume Down until fastboot appears,
   then connect the USB cable.
2. Run `fastboot devices -l`. Verify the tablet's serial number and replace
   `SERIAL` below with that number. Stop if the tablet is missing.
3. **The following command erases all of userdata.** Write the system image
   and wait for every part to report `OKAY`.

   ```sh
   fastboot -s SERIAL flash userdata debian-armhf.img
   ```

4. Boot the kernel once without writing it to the boot partition.

   ```sh
   fastboot -s SERIAL boot boot.img
   ```

5. Wait for GNOME Initial Setup. Choose a language and keyboard layout,
   create the owner's account and set a password. The on-screen keyboard
   is enabled and display scaling is set to 200%. Check input and networking.
   Until you flash the boot image, always restart into fastboot.
6. Shut down from GNOME, return to fastboot with the tablet buttons and
   verify the serial number again. Once the trial boot succeeds, install the
   kernel and restart.

   ```sh
   fastboot -s SERIAL flash boot boot.img
   fastboot -s SERIAL reboot
   ```

Stop on any write error. The trial boot is temporary. Writing userdata is
permanent.

## If the tablet fails to boot

Return to fastboot. Verify the SHA-256 checksums of both images and check that
they belong to the same release. Retry `fastboot -s SERIAL boot boot.img`.
If the bootloader rejects the image, save the error message. Leave the
partitions and partition table intact.

To return to an earlier release, use its matching kernel modules and boot
image. To restore Android, follow the previous system's installation guide,
then restore your backup. Flashing the old `boot.img` alone cannot restore
the erased system.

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

Follow the instructions for the next release to update the kernel or
graphics stack. Writing userdata again erases your files and user accounts.

The public kernel disables the UART-D debug console. The public image contains
no SSH server or developer keys.
