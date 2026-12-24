# Mi Pad hardware support

These results cover the [development branch](series) on the Xiaomi Mi Pad
(`mocha`). The [public image](INSTALL.md) may include an older kernel.

[Battery drain](#estimated-battery-drain) · [Hardware references](#hardware-references)

| Hardware | Status | What to expect |
| --- | --- | --- |
| Display and backlight | ✅ Working | The Sharp panel displays 1536 × 2048 at 60 Hz across both halves. Brightness is adjustable. |
| 3D graphics · GK20A | ✅ Working | Nouveau and [SmokeMesa](https://github.com/arttttt/SmokeMesa) accelerate GNOME on Wayland and OpenGL ES apps. The GPU supply turns off in LP0. |
| Touch · Atmel mXT1664T | ✅ Working | Gestures work on the `no_dummy` variant (firmware `1.0.AA`, user ID `0x00`). Touch stopped responding once after two LP0 cycles. |
| CPU and memory | ✅ Working | All four fast Cortex-A15 cores run. CPU and memory clocks scale with load. |
| Voltage scaling | 🟡 Partial | The CPU and GPU supplies follow their clocks. The SoC supply, which also feeds the memory controller, stays at its boot voltage. |
| Low-power CPU core | ✅ Working | Background work moves to the fifth core while the screen is off. Disabled by default. To enable it, write `1` to `/sys/module/cluster_tegra124/parameters/mode`. |
| Internal storage · eMMC | ✅ Working | Debian boots from eMMC. File contents matched after repeated sleep cycles. |
| Temperature and cooling | ✅ Working | Temperature readings are available. CPU and GPU clocks respond to thermal limits. |
| Battery monitoring | ✅ Working | The BQ27520 reports charge level. The INA231 measures current into or out of the battery. |
| Wall charging · BQ24192 | ✅ Working | The battery gained charge after switching from a computer to a wall adapter. |
| USB device mode | ✅ Working | The public image uses USB for charging only. The [development image](DEBIAN.md#connect-over-usb) also provides Ethernet and SSH. |
| Reboot | ✅ Working | Debian can restart normally or reboot into OrangeFox or fastboot. |
| Power button and RTC alarms | ✅ Working | A short press wakes the tablet. Both the Tegra and Palmas alarms can wake it from LP0 and LP1. |
| LP1 and suspend to idle | ✅ Working | The tablet enters both modes and wakes from them. The kernel selects LP1 if the warm boot image is missing at startup. |
| Deep sleep · LP0 | ✅ Working | This is the default sleep mode. The CPU and most of the SoC lose power while memory keeps its contents. See [battery drain](#estimated-battery-drain). |
| Wi-Fi · BCM4354 | 🟡 Partial | Scanning and data transfer work. Connecting can time out at startup. Wi-Fi can stay offline after wake. |
| Bluetooth · BCM4354 | 🟡 Partial | GNOME detects the controller and BLE scans work. Pairing and reconnecting accessories still need testing. |
| Charging from a computer | 🟡 Partial | The battery can drain with the screen on, even when the USB port supplies power. |
| Audio · RT5671 and TFA9890 | ❌ Unsupported | Speakers, headphones and microphone are unavailable. |
| Front and rear cameras | ❌ Unsupported | No capture from the OV5693 or IMX179. |
| Touch · Synaptics | ❌ Unsupported | The current kernel only enables the Atmel touchscreen. |
| Motion sensors · LSM6DB0 | ❌ Unsupported | Automatic screen rotation is unavailable. |
| Video decoding and encoding | ❌ Unsupported | Hardware video codecs are unavailable. Video playback uses the CPU. |
| Power off via PSCI | ❌ Unsupported | The tested firmware halted on `SYSTEM_OFF` and left the tablet powered on. |
| Touch · other Atmel variants | ⚪ Unverified | The mXT1664T `with_dummy` and mXT1066T still need tests on matching tablets. |
| microSD | ⚪ Unverified | Debian detects the controller. Card access and hotplug remain untested. |
| USB host · OTG | ⚪ Unverified | No test with a USB peripheral attached. |
| Video compositor · VIC | ⚪ Unverified | The driver loads. Hardware frame processing remains untested. |
| Ambient light · ISL29035 | ⚪ Unverified | The driver loads. Light readings and automatic brightness remain untested. |
| Volume keys and cover sensors | ⚪ Unverified | The input drivers load. Button presses and lid events need checking in Debian. |
| Status LED and key backlight | ⚪ Unverified | The LP5521 and PWM drivers load. The lights still need a visual check. |

## Estimated battery drain

These estimates use the measured full charge capacity of **4,812 mAh** on
one tablet. Each row projects short samples to one hour at the same rate.

| Mode | Measured without USB | Estimated use in 1 h | Share of capacity |
| --- | --- | ---: | ---: |
| Deep sleep (LP0) | 17 mA average during sleep | ≈17 mAh | 0.4% |
| Suspend to idle (`s2idle`) | 6 mAh in 120.35 s | ≈180 mAh | 3.7% |
| GNOME idle, screen on | 514 mA average over 60 s | ≈514 mAh | 10.7% |

**Conditions.** LP0 was measured on 24 December 2026 with
`7.3.9-smoke-dcdaebbfdd9b`, a battery at about 80% and 32 °C, and Wi-Fi on.
The charger input was suspended (`f_en_hiz`), so the battery fed the tablet.
The previous build, which kept the GPU supply on in sleep, drew 20 mA.

For the other rows, the [test build](https://github.com/arttttt/SmokeMainline/commit/897e9190ac8a5c4081d5c58a4f8bb19dd8019f37)
ran `7.3.9-smoke-4e7bb538485f` from eMMC with UART logging enabled.
The battery was at 53% and about 30 °C. Bluetooth was on. Wi-Fi was on
but disconnected. Screen brightness was 12/255 while awake.

**Accuracy.** The LP0 figure is the mean of four sleeps and leaves out entry
and wake. The `s2idle` sample covers one cycle with both. A 1 mAh step in the
gauge changes its hourly estimate by about 30 mAh. There is no comparable LP1
sample yet. Overnight drain needs longer measurements.

<details>
<summary>How to reproduce the estimates</summary>

For LP0, raise the averaging of the INA231 until one conversion takes about
8.6 seconds, start it so that it begins and ends during a 20 second sleep and
read the current after waking.

For `s2idle`, read `charge_now` before requesting suspend and immediately
after waking. Convert the difference from µAh to mAh, then multiply by
3,600 and divide by elapsed seconds. The table rounds the result to the
nearest 10 mAh.

For GNOME, average the INA231 discharge current sampled once per second over a
minute. Divide the unrounded one-hour drain by `charge_full` in mAh and multiply by 100.

</details>

## Hardware references

- [NVIDIA Tegra K1 Technical Reference Manual](https://developer.nvidia.com/embedded/tegra-k1-reference) · DP-06905-001, v03p, 15 October 2014. See chapters 5, 8 and 9 for clocks, sleep modes and PMC registers. Keep downloaded copies local.
- [TI TPS65913 and TPS65914 register map](Documentation/hardware/TPS65913-TPS65914-SWCU132.pdf) · SWCU132. [Original PDF](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/196/swcu132.pdf) · [TI terms](https://www.ti.com/en-us/legal/terms-conditions/terms-of-use)
- [Mi Pad device tree](https://github.com/arttttt/SmokeMainline/blob/d88db0afbbce4f1e9d73fcd16ec4ed872b6a5bc5/arch/arm/boot/dts/nvidia/tegra124-xiaomi-mocha.dts) · [Tegra124 device tree](https://github.com/arttttt/SmokeMainline/blob/d88db0afbbce4f1e9d73fcd16ec4ed872b6a5bc5/arch/arm/boot/dts/nvidia/tegra124.dtsi) · [SmokeR24.1 board wiring](https://github.com/arttttt/SmokeR24.1-kernel/blob/26efd3919ceaf491b9635c33acbb772ed46c9809/arch/arm/boot/dts/tegra124-mocha.dts)
