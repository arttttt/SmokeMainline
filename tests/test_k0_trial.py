# SPDX-License-Identifier: GPL-2.0-only
"""Run the Manager transaction against host-signed working and trial trees."""
from hashlib import sha256
from pathlib import Path
import os
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile

import test_k0
from k0_app import record


def report(plan, trial=False, pending=False, old=False):
    role = 2 if trial else 1
    kit = plan[480:512] if trial else plan[288:320]
    data = struct.pack('>5sBBB8s32s32sBBBBI32s8x', b'K0BR\1' if old else b'K0BR\2', 1, role, 0,
                       plan[8:16][::-1], kit, sha256(plan).digest(), pending, plan[17],
                       0, role, 30000 if pending else 0, kit)
    return data if old else data + b'\1\3APP'.ljust(48, b'\0')


class CopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('pkg-config') or subprocess.call(['pkg-config', '--exists', 'openssl']):
            raise unittest.SkipTest('OpenSSL development headers required')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / 'copy'
        tests = Path(__file__).resolve().parent
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                        tests.parent / 'rootfs/apps/mipad-manager', tests / 'k0_copy.cpp',
                        '-o', cls.exe, *shlex.split(flags), *test_k0.k0.fdt_flags()], check=True)


class Trial(CopyTests):
    def setUp(self):
        f = test_k0.Staging()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.live, self.next = f.root / 'live', f.root / 'next'
        self.tail = self.live / 'tail.bin'
        self.result = f.root / 'result'
        self.plan = self.live / 'APP/kernels/plan.bin'
        self.key = self.live / 'k0-public.raw'
        self.f = f
        self.one, self.two = f.source(1), f.source(2)
        test_k0.k0.stage(self.live, f.key, 1, self.one)
        test_k0.k0.stage(self.next, f.key, 2, self.one, self.two)
        self.result.write_bytes(report(self.plan.read_bytes()))
        self.tail.write_bytes(bytes(1 << 20))
        self.release = '7.3.9-smoke-1'

    def run_copy(self, operation=None, value=0, ok=True):
        proc = subprocess.run([self.exe, self.live, self.key, self.result, self.release,
                               'public', operation or self.next, str(value)], capture_output=True)
        self.assertEqual(proc.returncode, 0 if ok else 1, proc.stderr)
        return proc.stdout

    def working_release(self):
        source = self.f.root / 'working'
        test_k0.k0.stage(source, self.f.key, 2, self.two)
        kernel = self.plan.parent / 'kernel-2026.12.16.1/zImage'
        (self.live / 'embedded.sha256').write_bytes(sha256(kernel.read_bytes()).digest())
        return source

    def test_working_release(self):
        import publish
        source = self.working_release()
        publish.include_working_kernel(self.two, self.f.key, 2)
        data = (self.two / 'k0-working.bin').read_bytes()
        self.assertEqual(len(data), 1224)
        self.assertEqual(data, (source / 'k0-working.bin').read_bytes())
        shutil.copyfile(self.two / 'kernel.zip', source / 'kernel.zip')
        with zipfile.ZipFile(source / 'kernel.zip') as archive:
            for name in ('boot.img', 'smokemainline-kernel.deb'):
                (source / name).write_bytes(archive.read(name))
        target = source / 'transition.bin'
        old = self.plan.read_bytes()
        for offset in (0, 575, 576, 1087, 1088, 1223):
            edited = bytearray(data)
            edited[offset] ^= 1
            target.write_bytes(edited)
            self.run_copy('working-payload', source, False)
            self.assertFalse((source / 'trial').exists())
        target.write_bytes(data)
        self.run_copy('working-payload', source)
        self.assertEqual(self.plan.read_bytes(), data[:576])
        self.assertEqual((self.plan.parent / 'previous.bin').read_bytes(), old)
        self.assertEqual((self.plan.parent / 'kernel-2026.12.16.1/select.bin').read_bytes(), old)
        self.assertEqual((self.plan.parent / 'kernel-2026.12.16.2/select.bin').read_bytes(), data[:576])
        self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))
        self.run_copy('working', source, False)
        self.result.write_bytes(report(self.plan.read_bytes()))
        self.release = '7.3.9-smoke-2'
        self.run_copy('working', source, False)
        third = self.f.root / 'third'
        test_k0.k0.stage(third, self.f.key, 3, self.f.source(3))
        self.run_copy('working', third)
        self.assertEqual((self.plan.parent / 'previous.bin').read_bytes(), data[:576])
        for n in (1, 2, 3):
            self.assertTrue((self.live / f'UDA/usr/lib/modules/7.3.9-smoke-{n}/test.ko').is_file())
        self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))

    def test_working_refusals(self):
        source = self.working_release()
        old = self.plan.read_bytes()
        self.run_copy('working', self.next, False)
        choice = source / 'APP/kernels/kernel-2026.12.16.2/select.bin'
        new = choice.read_bytes()
        choice.write_bytes(old)
        self.run_copy('working', source, False)
        choice.write_bytes(new)
        conflict = self.live / 'UDA/usr/lib/modules/7.3.9-smoke-2/test.ko'
        conflict.parent.mkdir()
        conflict.write_bytes(b'keep me')
        self.run_copy('working', source, False)
        self.assertEqual(conflict.read_bytes(), b'keep me')
        self.assertEqual(self.plan.read_bytes(), old)
        self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))

    def test_working_sync_boundaries(self):
        source = self.working_release()
        old = self.plan.read_bytes()
        final = (source / 'APP/kernels/plan.bin').read_bytes()
        pristine = self.f.root / 'pristine'
        shutil.copytree(self.live, pristine)
        for full in (False, True):
            for point in range(1, 150, 2 if full else 1):
                shutil.rmtree(self.live)
                shutil.copytree(pristine, self.live)
                proc = subprocess.run([self.exe, self.live, self.key, self.result, self.release,
                                       'public', 'working', source], capture_output=True,
                                      env=dict(os.environ, SMOKE_TEST_SYNC=str(-point if full else point)))
                if not proc.returncode:
                    self.assertGreater(point, 20)
                    break
                self.assertEqual(proc.returncode, 1 if full else 80, (point, proc.stderr))
                current = self.plan.read_bytes()
                self.assertIn(current, (old, final))
                if current == old:
                    self.run_copy('working', source)
                self.assertEqual(self.plan.read_bytes(), final)
                self.assertEqual((self.plan.parent / 'previous.bin').read_bytes(), old)
                self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))
            else:
                self.fail('missing end of sync sequence')

    def pending(self):
        self.run_copy()
        plan = self.plan.read_bytes()
        tail = bytearray(self.tail.read_bytes())
        self.assertEqual(tail[:512], record(plan, 0))
        self.assertEqual(tail[524288:524800], record(plan, 0))
        tail[524288:524800] = record(plan, 1)
        self.tail.write_bytes(tail)
        self.result.write_bytes(report(plan, True, True))
        self.release = '7.3.9-smoke-2'
        return plan

    def test_release_payload(self):
        plan = (self.next / 'APP/kernels/plan.bin').read_bytes()
        sidecar = self.next / ('k0-' + plan[288:320].hex() + '.bin')
        target = self.next / 'transition.bin'
        data = sidecar.read_bytes()
        self.assertEqual(len(data), 1800)
        shutil.copyfile(self.two / 'kernel.zip', self.next / 'kernel.zip')
        with zipfile.ZipFile(self.next / 'kernel.zip') as archive:
            for name in ('boot.img', 'smokemainline-kernel.deb'):
                (self.next / name).write_bytes(archive.read(name))
        for offset in (0, 575, 576, 1151, 1152, 1663, 1664, 1799):
            edited = bytearray(data)
            edited[offset] ^= 1
            target.write_bytes(edited)
            self.run_copy('payload', self.next, False)
            self.assertFalse((self.next / 'trial').exists())
        target.write_bytes(data)
        self.run_copy('payload', self.next)
        self.assertEqual(self.plan.read_bytes(), plan)
        self.assertEqual(self.tail.read_bytes()[:512], record(plan, 0))

    def test_promote_and_update_again(self):
        plan = self.pending()
        self.assertEqual(self.run_copy('confirm', 2), b'2\n')
        expected = bytearray(bytes(1 << 20))
        expected[:512] = record(plan, 2)
        expected[524288:524800] = record(plan, 1)
        self.assertEqual(self.tail.read_bytes(), expected)
        self.run_copy('confirm', 2, False)
        self.result.write_bytes(report(plan, True))
        self.run_copy(ok=False)
        new = self.f.root / 'third'
        test_k0.k0.stage(new, self.f.key, 3, self.two, self.f.source(3))
        self.run_copy(new)
        self.assertEqual(self.plan.read_bytes()[128:320], plan[320:512])
        for version in (1, 2, 3):
            self.assertTrue((self.live / f'UDA/usr/lib/modules/7.3.9-smoke-{version}/test.ko').exists())

    def test_reject_confirmation(self):
        plan = self.pending()
        original = self.tail.read_bytes()
        self.run_copy('confirm', 0, False)
        self.run_copy('confirm', 1, False)
        self.release += '-other'
        self.run_copy('confirm', 2, False)
        self.release = '7.3.9-smoke-2'
        for file, offsets in [(self.result, (5, 6, 7, 15, 16, 48, 80, 81, 82, 83, 87, 88, 127)),
                              (self.tail, (0, 511, 524288, 524799)),
                              (self.plan, (575,)), (self.key, (0,)),
                              (self.live / 'manager' / self.release, (135,)),
                              (self.live / 'UDA/usr/lib/modules' / self.release / 'test.ko', (0,)),
                              (self.live / 'APP/kernels/kernel-2026.12.16.2/board.dtb', (0,))]:
            saved = file.read_bytes()
            for offset in offsets:
                with self.subTest(file=file, offset=offset):
                    changed = bytearray(saved)
                    changed[offset] ^= 1
                    file.write_bytes(changed)
                    before = self.tail.read_bytes()
                    self.run_copy('confirm', 2, False)
                    self.assertEqual(self.tail.read_bytes(), before)
                    file.write_bytes(saved)
        self.assertEqual(self.tail.read_bytes(), original)
        self.result.write_bytes(report(plan))
        self.run_copy('confirm', 2, False)
        self.run_copy(ok=False)

    def test_next_release_after_rollback(self):
        plan = self.pending()
        self.release = '7.3.9-smoke-1'
        result = bytearray(report(plan, True))
        result[6:8] = bytes([1, 7])
        result[16:48] = plan[288:320]
        self.result.write_bytes(result)
        self.run_copy(ok=False)
        same = self.f.root / 'replay'
        test_k0.k0.stage(same, self.f.key, 3, self.one, self.two)
        self.run_copy(same, ok=False)
        new = self.f.root / 'replacement'
        test_k0.k0.stage(new, self.f.key, 4, self.one, self.f.source(3))
        self.run_copy(new)
        self.assertEqual(self.plan.read_bytes()[128:320], plan[128:320])

    def test_interruptions(self):
        old = self.plan.read_bytes()
        for step in (1, 2, 3, 4):
            self.plan.write_bytes(old)
            self.tail.write_bytes(bytes(1 << 20))
            self.run_copy(value=step, ok=False)
            plan = self.plan.read_bytes()
            self.assertEqual(plan[128:320], old[128:320])
            self.assertEqual(plan[16], 0 if step < 4 else 2)
            if step == 4:
                self.assertEqual(self.tail.read_bytes()[:512], record(plan, 0))
                self.assertEqual(self.tail.read_bytes()[524288:524800], record(plan, 0))
            self.run_copy(ok=False)

    def test_continue_checkpoint_after_reboot(self):
        old = self.plan.read_bytes()
        final = (self.next / 'APP/kernels/plan.bin').read_bytes()
        for step in (1, 2, 3):
            self.plan.write_bytes(old)
            self.result.write_bytes(report(old))
            self.tail.write_bytes(bytes(1 << 20))
            self.run_copy(value=step, ok=False)
            checkpoint = self.plan.read_bytes()
            self.result.write_bytes(report(checkpoint))
            saved = self.tail.read_bytes()
            bad = bytearray(saved)
            bad[524288:524800] = record(final, 1)
            self.tail.write_bytes(bad)
            self.run_copy(ok=False)
            self.assertEqual(self.tail.read_bytes(), bad)
            self.tail.write_bytes(saved)
            journal = self.live / 'manager/transition.pending'
            data = journal.read_bytes()
            journal.write_bytes(data[1:])
            self.run_copy(ok=False)
            self.assertEqual(self.plan.read_bytes(), checkpoint)
            journal.write_bytes(data)
            self.run_copy()
            self.assertEqual(self.plan.read_bytes(), final)
            self.assertFalse(journal.exists())
            self.run_copy(ok=False)

    def test_sync_boundaries(self):
        old = self.plan.read_bytes()
        final = (self.next / 'APP/kernels/plan.bin').read_bytes()
        pristine = self.f.root / 'pristine'
        shutil.copytree(self.live, pristine)
        for full in (False, True):
            for point in range(1, 150, 2 if full else 1):
                shutil.rmtree(self.live)
                shutil.copytree(pristine, self.live)
                self.result.write_bytes(report(old))
                proc = subprocess.run([self.exe, self.live, self.key, self.result, self.release,
                                       'public', self.next, '0'], capture_output=True,
                                      env=dict(os.environ, SMOKE_TEST_SYNC=str(-point if full else point)))
                if not proc.returncode:
                    self.assertGreater(point, 20)
                    break
                self.assertEqual(proc.returncode, 1 if full else 80, (point, proc.stderr))
                current = self.plan.read_bytes()
                self.assertEqual(current[128:320], old[128:320])
                self.result.write_bytes(report(current))
                self.run_copy(ok=current != final)
                self.assertEqual(self.plan.read_bytes(), final)
                tail = self.tail.read_bytes()
                self.assertEqual(tail[:512], record(final, 0))
                self.assertEqual(tail[524288:524800], record(final, 0))
            else:
                self.fail('missing end of sync sequence')

    def test_foreign_staging(self):
        old = self.plan.read_bytes()
        temp = self.plan.parent / '.k0-kernel-2026.12.16.2.new'
        temp.mkdir()
        foreign = temp / 'other'
        foreign.write_bytes(b'preserve')
        self.run_copy(ok=False)
        self.assertEqual(foreign.read_bytes(), b'preserve')
        foreign.unlink()
        (temp / 'zImage').symlink_to(self.plan)
        self.run_copy(ok=False)
        (temp / 'zImage').unlink()
        (temp / 'zImage').write_bytes(b'truncated')
        self.run_copy(ok=False)
        self.assertEqual((temp / 'zImage').read_bytes(), b'truncated')
        shutil.rmtree(temp)
        conflict = self.plan.with_name('plan.bin.new')
        conflict.write_bytes(b'unrelated')
        self.run_copy(ok=False)
        self.assertEqual(conflict.read_bytes(), b'unrelated')
        self.assertEqual(self.plan.read_bytes(), old)
        self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))

    def test_dirty_initial_sectors(self):
        old = self.plan.read_bytes()
        data = bytearray(1 << 20)
        data[524289] = 1
        self.tail.write_bytes(data)
        self.run_copy(ok=False)
        self.assertEqual(self.plan.read_bytes(), old)
        self.assertEqual(self.tail.read_bytes(), data)

    def test_corrupt_candidate(self):
        old = self.plan.read_bytes()
        for item in ('manager/working.bin', 'APP/kernels/plan.bin',
                     'APP/kernels/kernel-2026.12.16.2/kit.bin',
                     'UDA/usr/lib/modules/7.3.9-smoke-2/test.ko'):
            path = self.next / item
            data = path.read_bytes()
            path.write_bytes(data[:-1])
            self.run_copy(ok=False)
            self.assertEqual(old, self.plan.read_bytes())
            self.assertEqual(self.tail.read_bytes(), bytes(1 << 20))
            path.write_bytes(data)
