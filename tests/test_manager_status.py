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
    assert(display_version("kernel", "7.3.9-smoke-f4277af8b3ed") == "7.3.9");
    assert(display_version("kernel", "7.4-rc1-smoke-aaa") == "7.4-rc1");
    assert(display_version("mesa", "26.3.2-0smoke2.3", "2026.12.16.12") == "26.3.2-2026.12.16.12");
    assert(display_version("manager", "2026.12.16.3", "2026.12.16.3") == "2026.12.16.3");
    assert(historical_date("kernel", "7.3.9-smoke-d5d7db6e0264", args[3]) == "2026.12.16");
    assert(historical_date("kernel", "7.3.9-smoke-f4277af8b3ed", args[3]).empty());
    assert(historical_date("mesa", "26.3.2-0smoke1797368668.1797290217", args[3]) == "2026.12.16");
    auto entry = read_status(args[1], args[2]);
    if (entry.available() && entry.local.find("-smoke-") != string::npos) {
        assert(entry.version == "7.3.9-smoke-bbb");
        assert(entry.target("kernel") == "7.3.9-2026.12.16.2");
        assert(entry.display("kernel", entry.local) == "7.3.9-2026.12.16.1");
    }
    if (entry.local == "7.3.9-smoke-bbb") {
        assert(!entry.available());
        assert(entry.display("kernel", entry.local) == "7.3.9-2026.12.16.2");
    }
    if (entry.local == "7.3.9-smoke-ccc") assert(entry.local_date.empty());
    std::cout << entry.state << "|" << entry.local << "|" << entry.changes;
}
''', text=True, check=True)

            def read(version, lang='en'):
                return subprocess.check_output([probe, record, version, app / 'history/versions.ini'], text=True,
                                               env=dict(os.environ, LANGUAGE=lang))

            record.write_text('available 1 2026.12.16\n')
            self.assertEqual(read('2026.12.16.1'), 'unknown|2026.12.16.1|')
            record.write_text('[release]\nstate=available\nsequence=2\ninstalled=2026.12.16\n'
                              'version=2026.12.16.1\ntag=manager-2026.12.16.1\nen=English\nru=Localized\n')
            self.assertEqual(read('2026.12.16'), 'available|2026.12.16|English')
            self.assertEqual(read('2026.12.16', 'ru'), 'available|2026.12.16|Localized')
            for version in ('2026.12.16.1', '2026.12.16.2', ''):
                self.assertEqual(read(version), f'unknown|{version}|')
            record.write_text('[release]\nstate=available\nsequence=2\ninstalled=v\nversion=v\n')
            self.assertEqual(read('v'), 'unknown|v|')
            old = '7.3.9-smoke-aaa'
            record.write_text(f'[release]\nstate=available\nsequence=1\ninstalled={old}\n'
                              'installed_date=2026.12.16.1\nversion=7.3.9-smoke-bbb\ndate=2026.12.16.2\nen=DSI\n')
            self.assertEqual(read(old), f'available|{old}|DSI')
            for suffix in ('bbb', 'ccc'):
                version = f'7.3.9-smoke-{suffix}'
                self.assertEqual(read(version), f'unknown|{version}|')
