# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the Mocha v0 format with small, non-bootable payloads."""

import hashlib
import subprocess
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bootimg


def image_fixture(command_line=bootimg.CMDLINE, tree=None):
    kernel = bytes(36) + struct.pack("<III", 0x016f2818, 0, 48)
    dt = tree or subprocess.check_output(['dtc', '-I', 'dts', '-O', 'dtb'],
        input=b'/dts-v1/; / { compatible = "xiaomi,mocha", "nvidia,tegra124"; chosen {}; };')
    ramdisk = b"r" * 2048  # Exactly one page: no extra padding.
    header = bytearray(2048)
    struct.pack_into("<8s9I", header, 0, b"ANDROID!", len(kernel), 0x10008000,
                     len(ramdisk), 0x12000000, 0, 0x10f00000, 0x10000100, 2048, len(dt))
    cmdline = command_line.encode()
    header[64:64 + len(cmdline)] = cmdline
    contents = b"".join(p + struct.pack("<I", len(p)) for p in (kernel, ramdisk, b"", dt))
    header[576:596] = hashlib.sha1(contents).digest()
    image = header + kernel.ljust(2048, b"\0") + ramdisk + dt + bytes(-len(dt) % 2048)
    return image, kernel, ramdisk, dt


class BootTests(unittest.TestCase):
    def test_multi_page_tree(self):
        source = b'/dts-v1/; / { compatible = "xiaomi,mocha", "nvidia,tegra124"; chosen {}; };'
        for size in (4096, 4097):
            with self.subTest(size=size):
                dt = subprocess.check_output(
                    ['dtc', '-I', 'dts', '-O', 'dtb', '-S', str(size)], input=source)
                self.assertEqual(len(dt), size)
                bootimg.verify(*image_fixture(tree=dt))

    def test_watchdog_is_explicit_and_checked_in_the_header(self):
        baseline = bootimg.cmdline(False)
        diagnostic = bootimg.cmdline(True)
        self.assertEqual(baseline, bootimg.CMDLINE)
        self.assertNotIn("watchdog", baseline)
        self.assertEqual(diagnostic.split()[len(baseline.split()):],
                         ["watchdog.handle_boot_enabled=0", "tegra_boot_watchdog=60",
                          "ignore_loglevel", "initcall_debug"])
        bootimg.verify(*image_fixture(diagnostic), diagnostic)
        for wrong in (baseline, diagnostic.replace("=60", "=120"),
                      diagnostic.replace("enabled=0", "enabled=1")):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "command line"):
                bootimg.verify(*image_fixture(wrong), diagnostic)
        with self.assertRaisesRegex(ValueError, "command line"):
            bootimg.verify(*image_fixture(diagnostic))

    def test_sections_and_legacy_id(self):
        image, kernel, ramdisk, dt = image_fixture()
        bootimg.validate_payloads(kernel, dt)
        bootimg.verify(image, kernel, ramdisk, dt)
        for offset in (0, 8, 12, 24, 36, 40, 64, 576, 2048, 4096, 6144):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bad = image.copy()
                bad[offset] ^= 1
                bootimg.verify(bad, kernel, ramdisk, dt)
        for bad in (image[:100], image[:-1], image + bytes(2048)):
            with self.assertRaises(ValueError):
                bootimg.verify(bad, kernel, ramdisk, dt)

    def test_appended_tree_and_missing_legacy_dt(self):
        image, kernel, ramdisk, dt = image_fixture()
        for z, tree in ((b"", dt), (kernel + dt, dt), (kernel, dt[:-1]),
                        (kernel, dt.replace(b"mocha", b"other"))):
            with self.assertRaises(ValueError):
                bootimg.validate_payloads(z, tree)
        struct.pack_into("<I", image, 40, 0)
        with self.assertRaisesRegex(ValueError, "--dt"):
            bootimg.verify(image[:-2048], kernel, ramdisk, dt)

    def test_static_arm_busybox(self):
        elf = bytearray(116)
        elf[:6] = b"\x7fELF\x01\x01"
        struct.pack_into("<HH", elf, 16, 2, 40)
        struct.pack_into("<I", elf, 28, 52)
        struct.pack_into("<HH", elf, 42, 32, 2)
        struct.pack_into("<I", elf, 52, 1)
        bootimg.check_busybox(elf)
        struct.pack_into("<I", elf, 84, 3)  # PT_INTERP
        for bad in (elf, elf[:-1], b"not an executable"):
            with self.assertRaises(ValueError):
                bootimg.check_busybox(bad)
