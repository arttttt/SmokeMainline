# SPDX-License-Identifier: GPL-2.0-only
"""Dev working plans, with interrupted delivery to a disposable APP."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import os

import test_k0
import test_k0_trial
from test_bootimg import image_fixture
import k0
import k0_deploy


class BootInventory(unittest.TestCase):
    """Run the remote shell against a private, simulated boot."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = b'working plan'
        self.digest = sha256(self.plan).hexdigest()
        self.row = 'dev-a release ' + 'a' * 64 + ' 1 1 0 0 0 0\n'
        self.listing = self.digest + ' 0\n' + self.row
        self.unit = ('ActiveState=inactive\nConditionResult=yes\nResult=success\n'
                     'ExecMainStatus=0\nExecMainExitTimestampMonotonic=12000\n')
        (self.root / 'unit').write_text(self.unit)
        (self.root / 'k0-kernels').write_text(self.listing)
        os.utime(self.root / 'k0-kernels', (10, 10))
        (self.root / 'k0-status').write_text('development v1 ' + 'a' * 64 + ' ' + 'b' * 64 + ' updated\n')
        (self.root / 'boot_id').write_text('boot')
        (self.root / 'mountinfo').write_text('1 0 1:0 / / rw\n')
        (self.root / 'stat').write_text('0 0 0 0 2 0 0 0 0 0 0 0 0 0 0\n')
        with patch.dict(os.environ, K0_SERIAL='ABC'):
            self.tablet = k0_deploy.Tablet()
        self.tablet.guard = ''
        self.tablet.run = self.shell
        self.tablet.inventory = Mock(return_value='rescanned')

    def shell(self, command, **kwargs):
        script = command.replace(k0_deploy.LOCK, 'locked=yes\n')
        script = script.replace('/proc/sys/kernel/random/boot_id', 'boot_id')
        script = script.replace('/run/smoke', '.').replace('/var/lib/mipad-manager/', './')
        script = script.replace('/sys/class/block/$app/stat', 'stat')
        script = script.replace('/proc/self/mountinfo', 'mountinfo')
        stubs = '''
systemctl() { if [ "$1" = is-active ]; then echo inactive; else cat unit; fi; }
readlink() { echo APP; }
debugfs() { test "$locked" = yes && printf 'working plan'; }
findmnt() { echo tmpfs; }
find() { if [ -f changed ]; then echo module; fi; }
'''
        return subprocess.check_output(['sh', '-eu', '-c', stubs + script], cwd=self.root)

    def test_completed_scan_and_zero_sector_flush(self):
        digest, rows = self.tablet.boot_inventory('boot', self.plan)
        self.assertEqual(digest, self.digest)
        self.assertEqual(rows['dev-a'], self.row.split())
        self.tablet.inventory.assert_not_called()

    @patch('builtins.print')
    def test_rescan_when_uncertain(self, _print):
        for field in ('Result=failed', 'ConditionResult=no', 'ActiveState=activating',
                      'ExecMainStatus=1', 'ExecMainExitTimestampMonotonic=0'):
            key = field.split('=')[0]
            (self.root / 'unit').write_text('\n'.join(
                field if line.startswith(key + '=') else line for line in self.unit.splitlines()))
            self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned', field)
        (self.root / 'unit').write_text(self.unit)
        for index in (7, 9, 14):
            fields = ['0'] * 15
            fields[index - 1] = '1'
            (self.root / 'stat').write_text(' '.join(fields) + '\n')
            self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned')
        (self.root / 'stat').write_text('0 ' * 15 + '\n')
        (self.root / 'changed').touch()
        self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned')
        (self.root / 'changed').unlink()
        (self.root / 'mountinfo').write_text('2 1 1:1 / /usr/lib/modules/release rw\n')
        self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned')
        (self.root / 'mountinfo').write_text('1 0 1:0 / / rw\n')
        os.utime(self.root / 'k0-status', (5, 5))
        self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned')
        os.utime(self.root / 'k0-status', None)
        (self.root / 'k0-kernels').unlink()
        self.assertEqual(self.tablet.boot_inventory('boot', self.plan), 'rescanned')

    def test_wrong_boot_or_plan_stops(self):
        for boot, plan in [('other', self.plan), ('boot', b'other')]:
            with self.assertRaises(subprocess.CalledProcessError):
                self.tablet.boot_inventory(boot, plan)
        self.tablet.inventory.assert_not_called()

    def test_reject_partial_or_ambiguous_inventory(self):
        for bad in ['', self.digest + ' 0\n', self.listing.replace(' 0\n', ' 1\n', 1),
                    self.listing + self.row, self.listing.replace('1 1', '1 0'),
                    self.listing + self.row.replace('1 1', '0 0'), self.listing[:-3]]:
            with self.assertRaises(ValueError):
                k0_deploy.parse_inventory(bad.encode())

    def test_verify_entire_kit_set_on_install_and_selection(self):
        old = {'dev-b': ['dev-b', 'old', 'b' * 64, '0', '0']}
        new = {**old, 'dev-a': self.row.split()}
        args = ('dev-a', 'release', 'a' * 64)
        k0_deploy.check_kits(old, new, *args)
        k0_deploy.check_kits(new, new, *args)
        for bad in [old, {'dev-a': new['dev-a']}, {**new, 'dev-b': ['dev-b', 'old', 'c' * 64]}]:
            with self.assertRaises(ValueError):
                k0_deploy.check_kits(old, bad, *args)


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
