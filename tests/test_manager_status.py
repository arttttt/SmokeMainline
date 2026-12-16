# SPDX-License-Identifier: GPL-2.0-only
"""Read the same cached state as the manager and its session indicator."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest


class ManagerStatusTest(unittest.TestCase):
    def test_installed_version_controls_cached_offers(self):
        if not shutil.which("pkg-config") or subprocess.call(["pkg-config", "--exists", "gio-2.0"]):
            self.skipTest("Requires GLib development headers")
        app = Path(__file__).resolve().parents[1] / "rootfs/apps/mipad-manager"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "gio-2.0"], text=True)
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / 'status'
            record = Path(tmp) / 'manager.status'
            subprocess.run(['c++', '-std=c++17', '-I', app, '-x', 'c++', '-', '-o', probe,
                            *shlex.split(flags)], input=r'''
#include "common.hpp"
#include <cassert>
#include <iostream>
int main(int, char **args) {
    assert(display_version("kernel", "7.3.9-smoke-d5d7db6e0264") == "7.3.9");
    assert(display_version("kernel", "7.4-rc1-smoke-aaa") == "7.4-rc1");
    assert(display_version("mesa", "26.3.2-0smoke1797368668.1797290217") == "26.3.2");
    assert(display_version("manager", "2026.12.16.3") == "2026.12.16.3");
    auto entry = read_status(args[1], args[2]);
    if (entry.available() && entry.local.find("-smoke-") != string::npos) {
        assert(entry.version == "7.3.9-smoke-d5d7db6e0264");
        assert(entry.target("kernel") == "7.3.9 · status.new_build");
    }
    std::cout << entry.state << "|" << entry.local << "|" << entry.changes;
}
''', text=True, check=True)

            def read(version, lang='en'):
                return subprocess.check_output([probe, record, version], text=True,
                                               env=dict(os.environ, LANGUAGE=lang))

            record.write_text('available 1 2026.12.16\n')
            self.assertEqual(read('2026.12.16.1'), 'unknown|2026.12.16.1|')
            record.write_text('[release]\nstate=available\nsequence=2\ninstalled=2026.12.16\n'
                              'version=2026.12.16.1\ntag=manager-2026.12.16.1\nen=English\nru=Русский\n')
            self.assertEqual(read('2026.12.16'), 'available|2026.12.16|English')
            self.assertEqual(read('2026.12.16', 'ru'), 'available|2026.12.16|Русский')
            for version in ('2026.12.16.1', '2026.12.16.2', ''):
                self.assertEqual(read(version), f'unknown|{version}|')
            record.write_text('[release]\nstate=available\nsequence=2\ninstalled=v\nversion=v\n')
            self.assertEqual(read('v'), 'unknown|v|')
            old = '7.3.9-smoke-f4277af8b3ed'
            record.write_text(f'[release]\nstate=available\nsequence=1\ninstalled={old}\n'
                              'version=7.3.9-smoke-d5d7db6e0264\ntag=kernel-2026.12.16\nen=DSI\n')
            self.assertEqual(read(old), f'available|{old}|DSI')
