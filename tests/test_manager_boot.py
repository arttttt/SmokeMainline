# SPDX-License-Identifier: GPL-2.0-only
"""Test the legacy LNX writer's layout checks on ordinary host files."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_bootimg import image_fixture


class BootLayout(unittest.TestCase):
    def test_standalone_only(self):
        app = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager'
        with tempfile.TemporaryDirectory() as work:
            probe = Path(work) / 'probe'
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', app,
                            '-x', 'c++', '-', '-o', probe], input='''
#include "boot.hpp"
#include <fstream>
int main(int, char **argv) {
    std::ifstream input(argv[1], std::ios::binary);
    return standalone_boot(input) ? 0 : 1;
}
''', text=True, check=True)
            image = Path(work) / 'boot.img'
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
