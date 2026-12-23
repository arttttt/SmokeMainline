# SPDX-License-Identifier: GPL-2.0-only
"""Test the legacy LNX writer's layout checks on ordinary host files."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_bootimg import image_fixture
from k0 import fdt_flags


class BootLayout(unittest.TestCase):
    def test_standalone_only(self):
        app = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager'
        with tempfile.TemporaryDirectory() as work:
            probe = Path(work) / 'probe'
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', app,
                            '-x', 'c++', '-', '-o', probe, *fdt_flags()], input='''
#include "k0/boot.hpp"
#include <fstream>
int main(int, char **argv) {
    std::ifstream input(argv[1], std::ios::binary);
    return standalone_boot(input) ? 0 : 1;
}
''', text=True, check=True)
            image = Path(work) / 'boot.img'
            source = '''/dts-v1/; / {
                compatible = "xiaomi,mocha", "nvidia,tegra124";
                k0,framebuffer-handoff-v1 = <17>;
                chosen {};
                host1x@50000000 { dc@54200000 {
                    compatible = "nvidia,tegra124-dc";
                    phandle = <17>;
                    status = "okay";
                }; };
            };'''
            for change, replacement, allowed in [
                ('okay', 'okay', True), ('okay', 'ok', True), ('okay', 'disabled', False),
                ('<17>;', '<18>;', False), ('<17>;', '<17 0>;', False),
                ('<17>;', '<0>;', False), ('<17>;', '<0xffffffff>;', False),
                ('54200000', '54240000', False), ('tegra124-dc', 'tegra210-dc', False),
                ('host1x@50000000 {', 'host1x@50000000 { status = "disabled";', False),
                ('host1x@50000000 {', 'host1x@50000000 { status = "okay";', True),
                ('"nvidia,tegra124-dc"', '"vendor,dc", "nvidia,tegra124-dc"', True),
                ('phandle = <17>;', 'phandle = <17>; linux,phandle = <17>;', True),
                ('phandle = <17>;', 'phandle = <17>; linux,phandle = <18>;', False),
                ('phandle = <17>;', 'linux,phandle = <17>;', False),
                ('chosen {};', 'chosen { k0,boot-result = <1>; };', False),
                ('chosen {};', 'chosen { k0,signed-plan; };', False),
                ('chosen {};', 'chosen { other {}; };', False),
                ('chosen {};', 'chosen { stdout-path = "serial0:115200n8"; };', True),
                ('chosen {};', 'chosen {}; extra { k0,boot-result; };', False),
                ('chosen {};', 'extra { linux,phandle = <17>; };', False),
                ('chosen {};', 'fb { compatible = "simple-framebuffer"; };', False),
                ('k0,framebuffer-handoff-v1', 'k0,framebuffer-handoff-v2', False),
                ('k0,framebuffer-handoff-v1 = <17>;\n                chosen {};',
                 'chosen { k0,framebuffer-handoff-v1 = <17>; };', False),
            ]:
                with self.subTest(replacement=replacement):
                    dt = subprocess.check_output(['dtc', '-q', '-q', '-q', '-f', '-I', 'dts',
                                                  '-O', 'dtb', '-S', '85765'],
                        input=source.replace(change, replacement, 1).encode())
                    image.write_bytes(image_fixture(tree=dt)[0])
                    self.assertEqual(subprocess.run([probe, image]).returncode, int(not allowed))
            base = image_fixture()[0]
            for data, allowed in [(base, True), (base[:-2048], False),
                                  (base.replace(b'ANDROID!', b'xxxxxxxx'), False),
                                  (base[:6176] + b'k0,signed-plan' + base[6190:], False)]:
                image.write_bytes(data)
                self.assertEqual(subprocess.run([probe, image]).returncode, int(not allowed))
            for offset in (8, 24, 36, 40, 2048 + 36, 2048 + 44, 6144):
                bad = base.copy()
                bad[offset] ^= 1
                image.write_bytes(bad)
                self.assertEqual(subprocess.run([probe, image]).returncode, 1)
