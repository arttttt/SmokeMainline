# Mi Pad hardware support

These results cover the [development branch](series) on the Xiaomi Mi Pad
(`mocha`). The [public image](INSTALL.md) may include an older kernel.

All tests ran on one tablet with 2 GB of Samsung memory. Tablets with Hynix
memory and those with 3 GB are untested. The kernel has no memory timings for
them, so they cannot use deep sleep. See [memory variants](#memory-variants).

[Overview](#overview) · [Details](#details) · [Battery drain](#estimated-battery-drain) · [Hardware references](#hardware-references)

## Overview

| Area | Status | In short |
| --- | --- | --- |
| Display | ✅ Working | Full resolution at 60 Hz with adjustable brightness. |
| 3D graphics | ✅ Working | OpenGL ES acceleration through Nouveau and SmokeMesa. |
| CPU and memory | ✅ Working | Four fast cores and an optional low-power core. |
| Storage | ✅ Working | The internal eMMC works. microSD is untested. |
| Sleep | ✅ Working | LP0, LP1 and suspend to idle. |
| Power off and reboot | ✅ Working | The power button turns the tablet back on. |
| Touchscreen | 🟡 Partial | Tablets came with one of four touchscreens. One Atmel variant works, two are untested and Synaptics is unsupported. |
| Wi-Fi | 🟡 Partial | Works, but can fail to connect at startup or after wake. |
| Bluetooth | 🟡 Partial | Scanning works. Pairing is untested. |
| Battery and charging | 🟡 Partial | Charges, but slowly from a computer. The percentage can be wrong. |
| USB | 🟡 Partial | Works as a device. Host mode is untested. |
| Audio | ❌ Unsupported | No speakers, headphones or microphone. |
| Cameras | ❌ Unsupported | No front or rear camera. |
| Motion sensors | ❌ Unsupported | No acceleration or rotation readings. |
| Video codecs | ❌ Unsupported | No hardware decoding or encoding. |

## Details

### Display, graphics and touch

| Hardware | Status | What to expect |
| --- | --- | --- |
| Display and backlight | ✅ Working | The Sharp panel displays 1536 × 2048 at 60 Hz across both halves. Brightness is adjustable. The display controllers and the panel outputs of the SoC lose power while the screen is off. |
| 3D graphics · GK20A | ✅ Working | Nouveau and [SmokeMesa](https://github.com/arttttt/SmokeMesa) accelerate GNOME on Wayland and OpenGL ES apps. The GPU supply turns off after one second without work and stays off in every sleep mode. Sleep is canceled if the GPU is still busy after three seconds. |
| Touch · Atmel mXT1664T | ✅ Working | Gestures work on the `no_dummy` variant (firmware `1.0.AA`, user ID `0x00`). The controller sleeps while the screen is off. |
| Video compositor · VIC | 🟡 Partial | VIC03 processes ARGB frames at 150 and 300 MHz, including after LP0. The Debian boot image supplies the firmware. Application integration and YUV video paths remain untested. |
| Touch · other Atmel variants | ⚪ Unverified | The mXT1664T `with_dummy` and mXT1066T still need tests on matching tablets. |
| Video decoding and encoding | ❌ Unsupported | Hardware video codecs are unavailable. |
| Touch · Synaptics | ❌ Unsupported | The current kernel only enables the Atmel touchscreen. |

### Processor, memory and storage

| Hardware | Status | What to expect |
| --- | --- | --- |
| CPU and memory | ✅ Working | All four fast Cortex-A15 cores run. CPU and memory clocks scale with load. Hot memory is refreshed more often to keep its contents. The memory part depends on the [memory variant](#memory-variants). |
| Low-power CPU core | ✅ Working | Background work moves to the fifth core while the screen is off. Disabled by default. To enable it, write `1` to `/sys/module/cluster_tegra124/parameters/mode`. |
| Temperature and cooling | ✅ Working | Temperature readings are available. CPU and GPU clocks respond to thermal limits. Hardware slows both down if they still get too hot. As a last resort, the TMP451 is set to cut the power at 90 °C on the board or 100 °C at its CPU diode. This cut is untested. |
| Internal storage · eMMC | ✅ Working | HS200 runs at 163.2 MHz. Written data matched after repeated sleep cycles. A 200 MHz test on one SDW16G is insufficient to raise the default for all boards. |
| Voltage scaling | 🟡 Partial | The CPU and GPU supplies follow their clocks. The SoC supply, which also feeds the memory controller, stays at its boot voltage. |
| microSD | ⚪ Unverified | The controller is detected, and an empty slot has no power. Card access and hotplug remain untested. |

#### Memory variants

Tablets came with different memory chips. The kernel knows the timings of two
memory codes. Without timings the memory stays at 924 MHz, hot memory is not
refreshed more often, and the tablet uses suspend to idle instead of LP0.

| Memory | Status | What to expect |
| --- | --- | --- |
| Samsung, 2 GB | ✅ Working | Memory clocks, faster refresh and LP0 work. |
| Hynix, 2 GB | ⚪ Unverified | No timings for the code that the bootloader reports. The battery drains much faster in sleep. |
| Samsung, 3 GB | ⚪ Unverified | Linux has never been started on this variant. The kernel is built without LPAE, so it cannot use the third gigabyte. No timings, so the battery would drain much faster in sleep. |

To see which case applies, look for `no memory timings for RAM code` in the
kernel log.

### Power and sleep

| Hardware | Status | What to expect |
| --- | --- | --- |
| Deep sleep · LP0 | ✅ Working | This is the default sleep mode. The CPU and most of the SoC lose power while memory keeps its contents. It needs a supported [memory variant](#memory-variants). See [battery drain](#estimated-battery-drain). |
| LP1 and suspend to idle | ✅ Working | The tablet enters both modes and wakes from them. The kernel selects LP1 if the warm boot image is missing at startup. |
| Power button and RTC alarms | ✅ Working | A short press wakes the tablet. Both the Tegra and Palmas alarms can wake it from LP0 and LP1. |
| Staying awake on external power | ✅ Working | While a powered cable is connected, the kernel refuses to suspend. The GNOME desktop turns the screen off when idle, and the power button turns it off and locks it. Where the bundled GNOME extension is not active, such as the login screen and the initial setup, the button only blinks the screen. |
| Reboot | ✅ Working | The tablet restarts normally or into OrangeFox or fastboot. |
| Power off | ✅ Working | The Palmas PMIC cuts the power. The power button turns the tablet on. If no USB cable was connected at power off, connecting one should too, but this is untested. |
| Wall charging · BQ24192 | ✅ Working | The battery charges from a wall adapter. |
| Charging by battery temperature | ✅ Working | Charging stops when the battery is below 0 °C or above 45 °C, and is slower near these limits. The temperature is not checked while the tablet sleeps or is off. |
| Battery monitoring | 🟡 Partial | The BQ27520 reports charge level, but the percentage can be too high. The INA231 measures current into or out of the battery. |
| Charging from a computer | 🟡 Partial | The battery charges more slowly than in OrangeFox and can drain with the screen on. |

### Connections

| Hardware | Status | What to expect |
| --- | --- | --- |
| USB device mode | ✅ Working | The public image uses USB for charging only. The [development image](DEBIAN.md#connect-over-usb) also provides Ethernet and SSH. |
| Wi-Fi · BCM4354 | 🟡 Partial | Scanning and data transfer work. Connecting can time out at startup. Wi-Fi can stay offline after wake. |
| Bluetooth · BCM4354 | 🟡 Partial | The controller starts and BLE scans work. The chip has no power while Bluetooth is off. Pairing and reconnecting accessories still need testing. |
| USB host · OTG | ⚪ Unverified | No test with a USB peripheral attached. |

### Audio, cameras and sensors

| Hardware | Status | What to expect |
| --- | --- | --- |
| Ambient light · ISL29035 | ⚪ Unverified | The driver loads. Light readings remain untested. |
| Volume keys | ⚪ Unverified | The input driver loads. Button presses still need a check. |
| Status LED and key backlight | ⚪ Unverified | The LP5521 and PWM drivers load. The lights still need a visual check. |
| Cover sensors | ❌ Unsupported | The device tree declares them as keys, so the system gets no lid events. |
| Audio · RT5671 and TFA9890 | ❌ Unsupported | Speakers, headphones and microphone are unavailable. |
| Front and rear cameras | ❌ Unsupported | No capture from the OV5693 or IMX179. |
| Motion sensors · LSM6DB0 | ❌ Unsupported | Acceleration and rotation readings are unavailable. |

## Estimated battery drain

These estimates use the measured full charge capacity of **4,812 mAh** on
one tablet. Each row projects short samples to one hour at the same rate.

| Mode | Measured without USB | Estimated use in 1 h | Share of capacity |
| --- | --- | ---: | ---: |
| Deep sleep (LP0) | 15 mA average during sleep | ≈15 mAh | 0.3% |
| Suspend to idle (`s2idle`) | 95 mA average during sleep | ≈95 mAh | 2.0% |
| Awake, screen and radios off | 83 mA median over 30 s | ≈83 mAh | 1.7% |
| GNOME idle, screen on | 368 mA average over 60 s | ≈368 mAh | 7.6% |

**Conditions.** LP0, `s2idle` and GNOME were measured on 28 December 2026 with
`7.3.11-smoke-98956e7912eb`, a battery at 63% and 30 °C, and Wi-Fi and Bluetooth
on. The screen showed a still picture at brightness 12/255.

The row with the screen and radios off was measured on 27 December 2026 with
`7.3.11-smoke-0fcc28ec0fb0` and a battery at 69%. GNOME, Wi-Fi and Bluetooth were
stopped. With a computer connected the same state draws 110 mA.

In every row the charger input was suspended (`f_en_hiz`), so the battery fed
the tablet. The USB role was `none`, which powers the controller down as without
a cable.

**Accuracy.** The LP0 and `s2idle` figures are the means of two sleeps of 22
seconds each and leave out entry and wake. There is no comparable LP1 sample
yet. Overnight drain needs longer measurements.

<details>
<summary>How to reproduce the estimates</summary>

The kernel refuses to suspend while a powered cable is connected, even with
`f_en_hiz` set. To measure sleep over USB, first write `disabled` to
`/sys/bus/i2c/devices/1-006b/power/wakeup`.

For LP0 and `s2idle`, raise the averaging of the INA231 until one conversion
takes about 8.6 seconds, so that a whole conversion fits into a 22 second sleep,
and read the current right after waking.

For GNOME, average the INA231 discharge current sampled once per second over a
minute. Divide the unrounded one-hour drain by `charge_full` in mAh and multiply by 100.

</details>

## Hardware references

- [NVIDIA Tegra K1 Technical Reference Manual](https://developer.nvidia.com/embedded/tegra-k1-reference) · DP-06905-001, v03p, 15 October 2014. See chapters 5, 8 and 9 for clocks, sleep modes and PMC registers. Keep downloaded copies local.
- [TI TPS65913 and TPS65914 register map](Documentation/hardware/TPS65913-TPS65914-SWCU132.pdf) · SWCU132. [Original PDF](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/196/swcu132.pdf) · [TI terms](https://www.ti.com/en-us/legal/terms-conditions/terms-of-use)
- [Mi Pad device tree](https://github.com/arttttt/SmokeMainline/blob/d88db0afbbce4f1e9d73fcd16ec4ed872b6a5bc5/arch/arm/boot/dts/nvidia/tegra124-xiaomi-mocha.dts) · [Tegra124 device tree](https://github.com/arttttt/SmokeMainline/blob/d88db0afbbce4f1e9d73fcd16ec4ed872b6a5bc5/arch/arm/boot/dts/nvidia/tegra124.dtsi) · [SmokeR24.1 board wiring](https://github.com/arttttt/SmokeR24.1-kernel/blob/26efd3919ceaf491b9635c33acbb772ed46c9809/arch/arm/boot/dts/tegra124-mocha.dts)
