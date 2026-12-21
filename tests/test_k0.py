# SPDX-License-Identifier: GPL-2.0-only
"""Host-only checks with disposable signing identities and synthetic kernels."""
from hashlib import sha256
import io
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_bootimg import image_fixture
from test_publish import manager_deb
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import k0


def package(version, wrong=False):
    data = io.BytesIO()
    module = bytearray(20)
    module[:6] = b'\x7fELF\x01\x01'
    module[18:20] = b'\x28\x00'
    module.extend(b'vermagic=' + (b'other' if wrong else version.encode()) + b' SMP')
    root = './usr/lib/modules/' + version
    with tarfile.open(fileobj=data, mode='w:xz') as ar:
        for name, blob in [(root + '/test.ko', module), (root + '/modules.dep', b'test.ko:\n'),
                           ('./usr/share/smokemainline/kernel-release', (version + '\n').encode())]:
            entry = tarfile.TarInfo(name)
            entry.size = len(blob)
            ar.addfile(entry, io.BytesIO(blob))
    payload = data.getvalue()
    return (manager_deb(version, k0.PACKAGE) + f'{"data.tar.xz":<48}{len(payload):<10}'.encode()
            + b'\x60\n' + payload)


class InputTree(unittest.TestCase):
    def test_chosen(self):
        source = """ /dts-v1/;
        / {
            #address-cells = <2>;
            #size-cells = <2>;
            compatible = "xiaomi,mocha", "nvidia,tegra124";
            chosen { };
            memory@80000000 { device_type = "memory"; reg = <0 0x80000000 0 0x80000000>; };
            psci { compatible = "arm,psci-0.2"; method = "smc"; };
            reserved-memory {
                #address-cells = <2>;
                #size-cells = <2>;
                ranges;
                ramoops@fd400000 { reg = <0 0xfd400000 0 0xc0000>; no-map; };
                reserved@fd4c0000 { reg = <0 0xfd4c0000 0 0x140000>; no-map; };
            };
        };
        """
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'board.dtb'
            for dev in (False, True):
                with self.subTest(dev=dev):
                    subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', path],
                                   input=source, text=True, check=True)
                    if dev:
                        subprocess.run(['fdtput', '-ts', path, '/chosen', 'stdout-path',
                                        'serial0:115200n8'], check=True)
                    k0.check_tree(path, dev)
                    dc = '/host1x@50000000/dc@54200000'
                    subprocess.run(['fdtput', '-p', '-ts', path, dc, 'compatible', 'nvidia,tegra124-dc'], check=True)
                    subprocess.run(['fdtput', '-tx', path, dc, 'phandle', '20'], check=True)
                    subprocess.run(['fdtput', '-tx', path, '/', 'k0,framebuffer-handoff-v1', '20'], check=True)
                    k0.check_tree(path, dev)
                    subprocess.run(['fdtput', '-tx', path, dc, 'phandle', '21'], check=True)
                    with self.assertRaisesRegex(ValueError, 'framebuffer reference'):
                        k0.check_tree(path, dev)
                    subprocess.run(['fdtput', '-p', '-ts', path, '/chosen/framebuffer',
                                    'status', 'disabled'], check=True)
                    with self.assertRaisesRegex(ValueError, 'child nodes'):
                        k0.check_tree(path, dev)


class Staging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = self.root / 'key'
        self.out = self.root / 'new'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'Ed25519', '-out', self.key], check=True)
        self.docs = {}
        # Signature checks on the release catalog are covered by test_publish.
        for mock in (patch.object(k0.component, 'verify_catalog', lambda blob, _: self.docs[blob]),
                     patch.object(k0, 'check_tree')):
            mock.start()
            self.addCleanup(mock.stop)

    def source(self, seq, wrong=False):
        folder = self.root / str(seq)
        folder.mkdir()
        label = str(seq).encode()
        (folder / 'latest.json').write_bytes(label)
        version = '7.3.9-smoke-' + str(seq)
        path = folder / 'kernel.zip'
        with zipfile.ZipFile(path, 'x') as archive:
            archive.writestr('boot.img', image_fixture(k0.bootimg.PUBLIC_ARGS)[0])
            archive.writestr('smokemainline-kernel.deb', package(version, wrong))
        self.docs[label] = dict(tag='kernel-2026.12.16.' + str(seq), version=version, peer='*',
                                sequence=seq, size=path.stat().st_size, sha256=k0.component.digest(path))
        return folder

    def verify(self, path, length):
        blob = path.read_bytes()
        self.assertEqual(len(blob), length)
        (self.root / 'msg').write_bytes(blob[:-64])
        (self.root / 'sig').write_bytes(blob[-64:])
        subprocess.run(['openssl', 'pkeyutl', '-verify', '-inkey', self.key, '-rawin',
                        '-in', self.root / 'msg', '-sigfile', self.root / 'sig'],
                       check=True, stdout=subprocess.DEVNULL)
        return blob

    def test_skip_release(self):
        working, trial = self.source(1), self.source(4)
        k0.stage(self.out, self.key, 7, working, trial)
        app = self.out / 'APP'
        plan = self.verify(app / 'kernels/plan.bin', 576)
        self.assertEqual(struct.unpack_from('<8sQBB', plan), (b'K0PLAN\1\0', 7, 2, 1))
        for index, seq in [(128, 1), (320, 4)]:
            name, version, digest, kit = struct.unpack_from('<64s64s32s32s', plan, index)
            folder = app / name.strip(b'\0').decode()[1:]
            record = self.verify(folder / 'kit.bin', 512)
            self.assertEqual(kit, sha256(record).digest())
            self.assertEqual(digest, record[276:308])
            self.assertEqual(record[84:148], version)
            self.assertEqual(struct.unpack_from('<I', record, 8), (seq,))
            self.assertTrue((self.out / 'UDA/usr/lib/modules' / version.strip(b'\0').decode() / 'test.ko').exists())
        self.assertFalse((self.out / 'UDA/usr/share').exists())
        with self.assertRaises(ValueError):
            k0.stage(self.out, self.key, 8, trial)
        self.assertEqual(plan, (app / 'kernels/plan.bin').read_bytes())

    def test_refuse_downgrade_and_mismatched_modules(self):
        working = self.source(3)
        for bad in (self.source(2), self.source(4, wrong=True)):
            with self.assertRaises(ValueError):
                k0.stage(self.out, self.key, 1, working, bad)
            self.assertFalse(self.out.exists())

    def test_bad_zip_and_paths(self):
        source = self.source(1)
        self.docs[b'1']['sha256'] = '00' * 32
        with self.assertRaisesRegex(ValueError, 'digest'):
            k0.stage(self.out, self.key, 1, source)
        for name in ('../escape', '/etc/escape', 'a//file'):
            with self.assertRaises(ValueError):
                k0.write_module(self.root, name, b'')
