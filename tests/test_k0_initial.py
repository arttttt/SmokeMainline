# SPDX-License-Identifier: GPL-2.0-only
"""Cross-check the Manager's first-install path against the host signer."""
from hashlib import sha256
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

import test_k0 as fixtures


class FirstInstall(unittest.TestCase):
    def test_existing_kernel(self):
        if not shutil.which('pkg-config') or subprocess.call(['pkg-config', '--exists', 'openssl']):
            self.skipTest('Requires OpenSSL development headers')
        app = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager'
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        setup = fixtures.Staging()
        setup.setUp()
        self.addCleanup(setup.doCleanups)
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / 'verify'
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', app,
                            '-x', 'c++', '-', '-o', exe, *shlex.split(flags), *fixtures.k0.fdt_flags()],
                           input=r'''
#include "k0/format.hpp"
#include <fstream>
#include <iostream>
#include <iterator>
int main(int, char **args) {
    auto read = [](const char *name) {
        std::ifstream f(name, std::ios::binary);
        return std::string(std::istreambuf_iterator<char>(f), {});
    };
    std::ifstream image(args[1], std::ios::binary);
    k0::InitialKit kit;
    if (!k0::initial_kit(image, args[2], args[3], read(args[4]), read(args[5]), read(args[6]), kit))
        return 1;
    std::cout << kit.directory << '\n';
    for (auto &section : kit.sections) std::cout << section;
}
''', text=True, check=True)
            source = setup.source(1)
            k0 = fixtures.k0
            k0.stage(setup.out, setup.key, 1, source)
            root = setup.out / 'APP/kernels'
            folder = root / 'kernel-2026.12.16.1'
            key = setup.out / 'k0-public.raw'
            image = Path(work) / 'lnx'
            plain, *parts = fixtures.image_fixture(k0.bootimg.PUBLIC_ARGS)
            image.write_bytes(plain + bytes(4096))
            command = [exe, image, '7.3.9-smoke-1', sha256(plain).hexdigest(), key,
                       root / 'plan.bin', folder / 'kit.bin']
            self.assertEqual(subprocess.check_output(command),
                             b'/kernels/kernel-2026.12.16.1\n' + b''.join(parts))
            for path, offset in [(key, 0), (command[5], 575), (command[6], 511),
                                 (image, 64), (image, 600), (image, 576), (image, 2048), (image, 4096), (image, 6190)]:
                with self.subTest(path=path, offset=offset):
                    saved = path.read_bytes()
                    data = bytearray(saved)
                    data[offset] ^= 1
                    path.write_bytes(data)
                    self.assertEqual(subprocess.run(command, stdout=subprocess.PIPE).returncode, 1)
                    path.write_bytes(saved)
            other = Path(work) / 'pair'
            k0.stage(other, setup.key, 2, source, setup.source(4))
            command[5] = other / 'APP/kernels/plan.bin'
            self.assertEqual(subprocess.run(command, stdout=subprocess.PIPE).returncode, 1)
