# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the same selection logic as the privileged helper on disposable kits."""
from hashlib import sha256
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_k0
from test_k0_trial import report


class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('pkg-config') or subprocess.call(['pkg-config', '--exists', 'openssl']):
            raise unittest.SkipTest('OpenSSL development headers required')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / 'inventory'
        app = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager'
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', app,
                        '-x', 'c++', '-', '-o', cls.exe, *shlex.split(flags), *test_k0.k0.fdt_flags()], check=True, text=True, input=r"""
#include "k0/model.hpp"
#include "k0/repair.hpp"
int main(int, char **args) try {
    k0::Copy store(args[1]);
    auto key = k0::read_file(store.tree.kernels.parent_path().parent_path() / "k0-public.raw", 32);
    if (k0::View(args[2]) == "mend") {
        auto staged = k0::staged(args[3]);
        k0::SignedKernel spare{key, staged.plan(), {}, {}};
        spare.kit = k0::read_file(staged.kernels / spare.slot().folder / "kit.bin", 512);
        spare.proof = k0::read_file(staged.proofs / spare.slot().release, 136);
        k0::mend_app(store.tree, staged, spare);
        return 0;
    }
    k0::Running boot{k0::read_file(args[2], k0::report_size), args[3], false};
    auto emergency = k0::read_file(args[4], 32);
    auto result = k0::View(args[5]) == "list" ? k0::inventory(store.tree, key, boot, emergency) :
        k0::manage_kernel(store, key, boot, emergency, args[6], args[7], k0::View(args[5]) == "remove",
                          [](const std::string &release) { return release == "7.3.9-smoke-3"; });
    std::cout << result.describe();
} catch (const std::exception &e) {
    std::cerr << e.what();
    return 1;
}
""")

    def setUp(self):
        f = test_k0.Staging()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.live = f.root / 'live'
        self.kernels = self.live / 'APP/kernels'
        self.plan = self.kernels / 'plan.bin'
        self.boot = f.root / 'report'
        self.emergency = f.root / 'fallback'
        self.hashes = {}
        for n in range(1, 5):
            src = f.source(n)
            stage = f.root / ('stage' + str(n))
            release = test_k0.k0.release
            def distinct_kernel(*args):
                tag, version, seq, parts, origin, package = release(*args)
                return tag, version, seq, (bytes([n]) + parts[0][1:], *parts[1:]), origin, package
            with patch.object(test_k0.k0, 'release', distinct_kernel):
                test_k0.k0.stage(stage, f.key, n, src)
            shutil.copytree(stage, self.live, dirs_exist_ok=True)
            self.hashes[n] = self.plan.read_bytes()[288:320].hex()
        self.release = '7.3.9-smoke-4'
        self.boot.write_bytes(report(self.plan.read_bytes()))
        self.tail = self.live / 'tail.bin'
        self.tail.write_bytes(bytes(1 << 20))
        self.emergency.write_bytes(bytes(32))

    def modules(self, n):
        return self.live / f'UDA/usr/lib/modules/7.3.9-smoke-{n}'

    def folder(self, n):
        return self.kernels / ('kernel-2026.12.16.' + str(n))

    def manage(self, op='list', n=1, ok=True, stale=False):
        before = self.plan.read_bytes()
        expected = '0'*64 if stale else sha256(before).hexdigest()
        result = subprocess.run([self.exe, self.live, self.boot, self.release, self.emergency,
                                 op, expected, self.hashes[n]], capture_output=True, text=True)
        self.assertEqual(result.returncode, int(not ok), result.stderr)
        if not ok or op != 'select':
            self.assertEqual(before, self.plan.read_bytes())
        self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))
        return result.stdout.splitlines()

    def test_select_and_restart(self):
        self.assertEqual(len(self.manage()), 5)
        self.manage('select', 4, ok=False)
        self.manage('select', 2, stale=True, ok=False)
        old = self.plan.read_bytes()
        rows = self.manage('select', 2)
        self.assertEqual((self.kernels / 'previous.bin').read_bytes(), old)
        self.assertEqual(self.plan.read_bytes(), (self.folder(2) / 'select.bin').read_bytes())
        self.assertIn(' 1 0 0 1 0 0', rows[1])
        self.manage('select', 3, ok=False)
        self.boot.write_bytes(report(self.plan.read_bytes()))
        self.release = '7.3.9-smoke-2'
        self.manage('select', 4)
        self.assertEqual(self.plan.read_bytes(), old)

    def test_protection(self):
        self.manage('remove', 1, ok=False)  # No identified emergency image.
        self.emergency.write_bytes((self.folder(1) / 'kit.bin').read_bytes()[344:376])
        for n in (1, 3, 4):  # Emergency, previous and current.
            self.manage('remove', n, ok=False)
        (self.folder(2) / 'select.bin').write_bytes(self.plan.read_bytes())
        self.manage('select', 2, ok=False)
        (self.folder(2) / 'select.bin').unlink()
        self.manage('select', 2, ok=False)
        # Selection reads the chosen kernel and modules, not the others.
        (self.folder(1) / 'board.dtb').write_bytes(b'changed')
        module = next((self.modules(3)).rglob('*.ko'))
        for file in (self.folder(3) / 'board.dtb', module):
            saved = file.read_bytes()
            file.write_bytes(b'changed')
            self.manage('select', 3, ok=False)
            file.write_bytes(saved)
        self.manage('select', 3)

    def test_remove(self):
        self.emergency.write_bytes((self.folder(1) / 'kit.bin').read_bytes()[344:376])
        extra = self.folder(2) / 'foreign'
        extra.write_text('leave me alone')
        self.manage('remove', 2, ok=False)
        extra.unlink()
        self.manage('remove', 2, stale=True, ok=False)
        proof = self.live / 'manager/7.3.9-smoke-2'
        self.assertTrue(self.modules(2).is_dir() and proof.is_file())
        left = self.modules(2).with_name('.retired-7.3.9-smoke-2')  # An interrupted removal.
        left.mkdir()
        (left / 'old').write_text('old')
        rows = self.manage()
        removed = self.manage('remove', 2)
        self.assertEqual(removed, [row for row in rows if ' 7.3.9-smoke-2 ' not in row])
        self.assertEqual(removed, self.manage())
        for path in (self.folder(2), self.modules(2), left, proof):
            self.assertFalse(path.exists())
        for n in (1, 3, 4):
            self.assertTrue(self.modules(n).is_dir())
        self.manage('remove', 2, ok=False)
        self.manage('select', 3)

    def test_remove_keeps_packaged_modules(self):
        self.emergency.write_bytes((self.folder(1) / 'kit.bin').read_bytes()[344:376])
        self.manage('select', 2)
        self.boot.write_bytes(report(self.plan.read_bytes()))
        self.release = '7.3.9-smoke-2'
        # Damaged contents must not prevent removal.
        (self.folder(3) / 'zImage').write_bytes(b'damaged')
        self.manage('remove', 3)
        self.assertFalse(self.folder(3).exists())
        self.assertTrue(self.modules(3).is_dir())

    def mend(self, selected, kernels):
        """Every result must be a complete layout that Manager can use."""
        subprocess.run([self.exe, self.live, 'mend', self.live.parent / 'stage1'], check=True, capture_output=True)
        self.boot.write_bytes(report(self.plan.read_bytes()))
        self.release = f'7.3.9-smoke-{selected}'
        self.emergency.write_bytes((self.folder(1) / 'kit.bin').read_bytes()[344:376])
        rows = self.manage()
        self.assertTrue(rows[0].endswith(' 0'), rows)
        self.assertEqual({int(row.split()[1][-1]) for row in rows[1:]}, set(kernels))
        self.assertEqual(rows[1].split()[1], self.release)

    def test_mend_keeps_intact_kernels(self):
        old = self.plan.read_bytes()
        for name in ('.retired-x', '.k0-kernel-2026.12.16.9.new', 'foreign'):
            (self.kernels / name).mkdir()
        (self.kernels / 'note').write_text('foreign')
        for name in ('plan.bin.new', 'previous.bin', 'previous.bin.new'):
            (self.kernels / name).write_bytes(b'cut')
        (self.folder(2) / 'select.bin').write_bytes(b'cut')
        shutil.copytree(self.folder(3), self.kernels / 'kernel-2026.12.16.8')
        self.mend(4, {1, 2, 3, 4})
        self.assertEqual(self.plan.read_bytes(), old)
        self.assertEqual((self.folder(4) / 'select.bin').read_bytes(), old)
        self.mend(4, {1, 2, 3, 4})

    def test_mend_damaged_kernels(self):
        (self.folder(2) / 'zImage').write_bytes(b'damaged')
        shutil.rmtree(self.modules(3))
        self.mend(4, {1, 4})
        # The selected kernel is damaged, so the emergency kernel starts.
        (self.folder(4) / 'board.dtb').unlink()
        self.mend(1, {1})

    def test_mend_selects_a_new_kernel(self):
        old = self.plan.read_bytes()
        shutil.rmtree(self.folder(1))
        self.mend(1, {1, 2, 3, 4})
        self.assertEqual((self.kernels / 'previous.bin').read_bytes(), old)
        # The replaced kernel can be selected again and then stays.
        self.manage('select', 4)
        self.assertEqual(self.plan.read_bytes(), old)
        self.mend(4, {1, 2, 3, 4})

    def test_mend_damaged_plan(self):
        for damage in (lambda: self.plan.unlink(), lambda: self.plan.write_bytes(bytes(576))):
            damage()
            self.mend(1, {1, 2, 3, 4})

    def test_bad_report_and_plan(self):
        self.boot.write_bytes(bytes(128))
        self.manage('select', 1, ok=False)
        self.plan.write_bytes(bytes(576))
        self.manage(ok=False)
