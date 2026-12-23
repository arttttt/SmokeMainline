# SPDX-License-Identifier: GPL-2.0-only
"""Read the same cached state as the manager and its session indicator."""
from pathlib import Path
import gettext
import io
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


class ManagerStatusTest(unittest.TestCase):
    def test_installed_version_controls_cached_offers(self):
        if not shutil.which("pkg-config") or subprocess.call(["pkg-config", "--exists", "gio-2.0"]):
            self.skipTest("Requires GLib development headers")
        app = Path(__file__).resolve().parents[1] / "rootfs/apps/mipad-manager"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "gio-2.0"], text=True)
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Path(tmp) / 'messages.inc'
            subprocess.run([sys.executable, 'tools/check-messages.py', catalog], cwd=app, check=True)
            probe = Path(tmp) / 'status'
            record = Path(tmp) / 'manager.status'
            subprocess.run(['c++', '-std=c++17', '-I', app, '-I', tmp, '-x', 'c++', '-', '-o', probe,
                            *shlex.split(flags)], input=r'''
#include "core/status.hpp"
#include <cassert>
#include <iostream>
int main(int argc, char **args) {
    string hash(64, 'a'), pub(64, 'b');
    LoaderStatus initial("plain " + hash);
    assert(initial.matches("kernel", pub, "kernel") && initial.asset() == hash);
    assert(!initial.matches("other", pub, "kernel"));
    LoaderStatus boot("working 2026.12.19 " + hash + " " + pub);
    assert(boot.matches("-", pub, "kernel") && boot.asset() == "loader");
    assert(!boot.matches("-", hash, "kernel"));
    assert(boot.binding("kernel") != initial.binding("kernel"));
    LoaderStatus broken("restore embedded 2026.12.21");
    assert(broken.restorable() && broken.eligible() && broken.reason == "embedded");
    assert(broken.matches("other", pub, "kernel") && !broken.installed() && !broken.initial());
    assert(broken.binding("kernel") != LoaderStatus("restore damaged").binding("kernel"));
    assert(!LoaderStatus("").eligible() && !LoaderStatus("diagnostic").eligible());
    assert(!LoaderStatus("development 2026.12.20 " + hash + " " + pub).eligible());
    assert(!LoaderStatus("plain " + string(64, '/')).eligible());
    if (argc > 1 && string(args[1]) == "--messages") {
        setlocale(LC_ALL, "");
        for (int i = 2; i < argc; ++i) std::cout << message_text(args[i]) << '\0';
        return 0;
    }
    if (argc == 3 && string(args[1]) == "--kernel") {
        auto file = fs::path(args[2]);
        auto dir = file.parent_path() / "k0";
        auto read = [&] { return read_status(file, "dev-build", kernel_restriction("kernel", dir)); };
        assert(read().available());
        fs::create_directory(dir);
        assert(read().state == "restricted");
        std::ofstream(dir / "profile") << "dev";
        auto cached = read();
        assert(cached.state == "development" && !cached.available() && cached.local == "dev-build");
        assert(cached.version.empty() && cached.changes.empty() && !cached.sequence);
        for (auto id : {"system", "mesa", "manager"}) assert(!kernel_restriction(id, dir));
        std::ofstream(dir / "working-only") << "1";
        assert(read().state == "development");
        std::ofstream(dir / "profile") << "public";
        assert(read().state == "restricted");
        auto ready = dir / "verified";
        std::ofstream(ready) << "3";
        assert(!kernel_restriction("kernel", dir, ready));
        assert(!read_status(file, "dev-build", nullptr, "3").available());
        std::ofstream(file, std::ios::app) << "working=3\n";
        assert(!read_status(file, "dev-build", nullptr, "3").available());
        std::ofstream(file) << "[release]\ninstalled=dev-build\nstate=available\nsequence=4\n"
                               "version=public-build\nworking=3\n";
        assert(read_status(file, "dev-build", nullptr, "3").available());
        assert(!read_status(file, "dev-build", nullptr, "4").available());
        fs::remove(dir / "working-only");
        assert(read().state == "unknown");
        std::ofstream(file) << "[release]\ninstalled=dev-build\nstate=restricted\n";
        assert(read().state == "unknown");
        return 0;
    }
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

            catalog.unlink()
            record.write_text('[release]\ninstalled=dev-build\nstate=available\nsequence=1\n'
                              'version=public-build\nen=Older release\n')
            subprocess.run([probe, '--kernel', record], check=True)
            for source, languages in [('en', ['C', 'fr_FR', 'en:ru']), ('ru', ['ru_RU.UTF-8', 'ru:en'])]:
                compiled = subprocess.check_output(['msgfmt', '-o', '-', app / 'po' / (source + '.po')])
                messages = gettext.GNUTranslations(io.BytesIO(compiled))._catalog
                messages.pop('')
                expected = ''.join(v + '\0' for v in messages.values())
                for lang in languages:
                    actual = subprocess.check_output([probe, '--messages', *messages], text=True,
                                                     env=dict(os.environ, LC_ALL='C', LANGUAGE=lang))
                    self.assertEqual(actual, expected, lang)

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
