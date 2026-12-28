<p align="center">
  <img src="Documentation/images/smokemainline.png" alt="SmokeMainline logo" width="128" height="128">
</p>

<h1 align="center">SmokeMainline</h1>

<p align="center">
  A mainline kernel for the <strong>first-generation Xiaomi Mi Pad</strong> (<code>mocha</code>)<br>
  NVIDIA Tegra K1 &nbsp;·&nbsp; Tegra124 &nbsp;·&nbsp; ARMv7
</p>

Debian boots from eMMC and runs GNOME on Wayland with hardware acceleration.
The development kernel uses LP0 for deep sleep when warm boot is available and
the [memory variant](DRIVERS.md#memory-variants) is supported.
Wi-Fi may fail to reconnect after waking.

[Installation](INSTALL.md) · [Hardware support](DRIVERS.md) · [Battery drain](DRIVERS.md#estimated-battery-drain) · [Build guide](BUILD.md) · [Patch series](series) · [Publishing](PUBLISHING.md)
