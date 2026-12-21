# SPDX-License-Identifier: GPL-2.0-only
"""Dev working plans, with interrupted delivery to a disposable APP."""
from hashlib import sha256
import json
import shutil
import subprocess
from unittest.mock import Mock, patch
import os

import test_k0
import test_k0_trial
from test_bootimg import image_fixture
import k0
import k0_deploy


def build(src, tag):
    src.mkdir()
    version = '7.3.9-smoke-' + tag * 12
    args = k0.bootimg.DEBIAN_ARGS
    image, kernel, ramdisk, dt = image_fixture(args)
    lib = f'lib/modules/{version}/'
    module = b'\x7fELF\1\1' + bytes(12) + b'\x28\0vermagic=' + version.encode() + b' SMP'
    files = {'boot-test.img': image, 'zImage': kernel, 'initramfs.cpio.gz': ramdisk,
             'tegra124-xiaomi-mocha.dtb': dt, lib + 'test.ko': module,
             lib + 'modules.dep': b'test.ko:\n'}
    for name, content in files.items():
        dest = src / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(content)
    info = dict(kernel_release=version, boot_image=dict(cmdline=args), boot_debian=True, dirty=False,
                public=False, kernel_override=False, source_tree=tag*40, patches_commit='b'*40,
                sha256={k: sha256(v).hexdigest() for k, v in files.items()})
    (src / 'build-info.json').write_text(json.dumps(info))
    return version


class Deploy(test_k0_trial.CopyTests):
    def setUp(self):
        f = test_k0.Staging()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.live, self.next = f.root / 'live', f.root / 'next'
        self.release = build(f.root / 'a', 'a')
        self.target = build(f.root / 'b', 'b')
        k0.stage(self.live, f.key, 5, f.root / 'a', dev=True)
        k0.stage(self.next, f.key, 6, f.root / 'b', dev=True)
        self.plan = self.live / 'APP/kernels/plan.bin'
        self.old = self.plan.read_bytes()
        report = bytearray(test_k0_trial.report(self.old))
        report[82] = 1
        (self.live / 'report').write_bytes(report)
        (self.live / 'tail.bin').write_bytes(bytes(1 << 20))
        (self.live / 'embedded.sha256').write_bytes(sha256((f.root / 'a/zImage').read_bytes()).digest())

    def attempt(self, ok, profile='dev'):
        p = subprocess.run([self.exe, self.live, self.live / 'k0-public.raw', self.live / 'report',
                            self.release, profile, 'working', self.next], capture_output=True)
        self.assertEqual(p.returncode, 0 if ok else 1, p.stderr)
        self.assertEqual((self.live / 'tail.bin').read_bytes(), bytes(1 << 20))
        if not ok:
            self.assertEqual(self.plan.read_bytes(), self.old)

    def test_reject_stale_report_and_fallback(self):
        report = (self.live / 'report').read_bytes()
        k0_deploy.check_report(report, self.old)
        for offset in (6, 8, 48, 80, 82, 83, 88):
            bad = bytearray(report)
            bad[offset] ^= 1
            with self.assertRaises(ValueError):
                k0_deploy.check_report(bad, self.old)

    @patch.dict(os.environ, K0_SERIAL='ABC')
    def test_disconnect_does_not_replay_or_reboot(self):
        tablet = k0_deploy.Tablet()
        new = (self.next / 'APP/kernels/plan.bin').read_bytes()
        for state, result in [(self.old, 'Original plan'), (new, 'already selected'),
                              (RuntimeError('offline'), 'Unknown plan')]:
            tablet.run = Mock(side_effect=[RuntimeError('lost connection'), state])
            with self.assertRaisesRegex(RuntimeError, result):
                tablet.publish('stage', b'', self.old, new)
            self.assertEqual(tablet.run.call_count, 2)
            self.assertIn('debugfs -R "cat /kernels/plan.bin"', tablet.run.call_args.args[0])

    def test_resume(self):
        self.attempt(False, 'public')
        kit = 'dev-' + 12 * 'b'
        for name in ['UDA/usr/lib/modules/' + self.target, 'APP/kernels/' + kit]:
            dest = self.live / name
            temp = dest.with_name('.k0-' + dest.name + '.new')
            temp.mkdir()
            part = next((self.next / name).iterdir())
            shutil.copyfile(part, temp / part.name)
        self.attempt(True)
        self.assertEqual(self.plan.read_bytes(), (self.next / 'APP/kernels/plan.bin').read_bytes())
        self.assertEqual((self.plan.parent / 'previous.bin').read_bytes(), self.old)

    def test_short_writes(self):
        current = self.live / 'UDA/usr/lib/modules' / self.release / 'test.ko'
        original = current.read_bytes()
        for folder, name in [('APP/kernels/dev-' + 'b' * 12, 'zImage'),
                             ('UDA/usr/lib/modules/' + self.target, 'test.ko')]:
            dest = self.live / folder
            temp = dest.with_name('.k0-' + dest.name + '.new')
            temp.mkdir()
            payload = (self.next / folder / name).read_bytes()
            (temp / name).write_bytes(payload[:len(payload)//2])
        (temp / name).write_bytes(b'wrong')
        self.attempt(False)
        self.assertEqual((temp / name).read_bytes(), b'wrong')
        (temp / name).write_bytes(payload[:8])
        self.attempt(True)
        self.assertEqual(current.read_bytes(), original)
        self.assertEqual((dest / name).read_bytes(), payload)
        self.assertEqual((self.plan.parent / 'previous.bin').read_bytes(), self.old)

    def test_incomplete_delivery(self):
        module = self.next / 'UDA/usr/lib/modules' / self.target / 'test.ko'
        original = module.read_bytes()
        module.unlink()
        self.attempt(False)
        module.write_bytes(original)
        self.attempt(True)

    def test_saved_modules_are_immutable(self):
        folder = self.live / 'UDA/usr/lib/modules' / self.target
        folder.mkdir()
        (folder / 'test.ko').write_bytes(b'other')
        self.attempt(False)
        self.assertEqual((folder / 'test.ko').read_bytes(), b'other')
        self.assertFalse((self.plan.parent / ('dev-' + 12 * 'b')).exists())
