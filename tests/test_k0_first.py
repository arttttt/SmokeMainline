# SPDX-License-Identifier: GPL-2.0-only
"""Cross-check a signed first installation, without disks or root."""
from hashlib import sha256
import json
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import unittest
from unittest.mock import patch
import zipfile
import zlib

import test_k0
import k0_install
import k0_lnx
import k0_loader


def gpt(root, count=128, mirror=8159):
    entries = bytearray(count * 128)
    for i, (name, start) in enumerate((('APP', 2048), ('LNX', 4096), ('UDA', 5120))):
        struct.pack_into('<16s16sQQ8x72s', entries, i * 128, b'Linux', name.encode(),
                         start, start + 1023, name.encode('utf-16le'))

    def header(here, other, table):
        data = bytearray(512)
        struct.pack_into('<8sII8xQQQQ16sQIII', data, 0, b'EFI PART', 0x10000, 92,
                         here, other, 34, 8158, b'test', table, count, 128, zlib.crc32(entries))
        struct.pack_into('<I', data, 16, zlib.crc32(data[:92]))
        return data

    (root / 'head').write_bytes((bytes(512) + header(1, 8191, 2) + entries).ljust(34 * 512, b'\0'))
    # Unused padding in the last sector is not part of the array CRC.
    offset = (mirror - 8159) * 512 if 8159 <= mirror <= 8191 else 0
    data = (bytes(offset) + entries)[:16384].ljust(16384, b'\xff')
    (root / 'tail').write_bytes(data + header(8191, 1, mirror))


class Installation(unittest.TestCase):
    def test_from_plain_kernel(self):
        if not shutil.which('pkg-config') or subprocess.call(['pkg-config', '--exists', 'openssl']):
            self.skipTest('Requires OpenSSL development headers')
        f = test_k0.Staging()
        f.setUp()
        self.addCleanup(f.doCleanups)
        root = f.root
        source = f.source(1)
        signer = root / 'sign'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'Ed25519', '-out', signer], check=True)

        def public(key, form='DER'):
            return subprocess.check_output(['openssl', 'pkey', '-in', key, '-pubout', '-outform', form])

        key = public(f.key)[-32:]
        (root / 'sign.pub').write_bytes(public(signer)[-32:])
        pem = root / 'public.pem'
        pem.write_bytes(public(signer, 'PEM'))
        template = struct.pack('<I28x', 64) + key
        loader = root / 'loader.zip'
        with zipfile.ZipFile(loader, 'w') as archive:
            archive.writestr('k0.template', template)
            archive.writestr('k0.json', json.dumps(dict(
                board='mocha', target='armv7a-none-eabi', version='2026.12.20',
                features=['firmware', 'mocha', 'handoff', 'split', 'verify', 'ext4'],
                size=64, size_word=0, sha256=sha256(template).hexdigest(), max_payload=1024)))
        digest = sha256(loader.read_bytes()).hexdigest()
        image = zipfile.ZipFile(source / 'kernel.zip').read('boot.img')
        (root / 'old').write_bytes(image + bytes(8192))
        test_k0.k0.stage(root / 'current', f.key, 1, source)
        # Observe the requested loader properties in the real composer.
        real_run = subprocess.run

        properties = []

        def run(args, **kw):
            if args[0] == 'fdtput':
                properties.append(args[5:])
            return real_run(args, **kw)

        old_report = patch.object(k0_lnx, 'REPORT', k0_lnx.OLD_REPORT)

        with patch.object(k0_install.component, 'PUBLIC', pem), patch('subprocess.run', run):
            k0_lnx.compose(image, loader.read_bytes(), digest, key)
            self.assertNotIn(['k0,display', '3'], properties)
            logo = root / 'logo.zip'
            with zipfile.ZipFile(loader) as src, zipfile.ZipFile(logo, 'w') as dst:
                meta = json.loads(src.read('k0.json'))
                meta['features'].extend(['display', 'logo'])
                dst.writestr('k0.json', json.dumps(meta))
                dst.writestr('k0.template', template)
            data = logo.read_bytes()
            # Later loaders keep this tree, so use the same display request.
            loader, digest = logo, sha256(data).hexdigest()
            (root / 'expected').write_bytes(k0_lnx.compose(image, data, digest, key))
            self.assertEqual(properties.count(['k0,display', '3']), 1)
            with self.assertRaises(ValueError):
                k0_install.build(source, loader, digest, f.key, f.key, root / 'invalid')
            with self.assertRaisesRegex(ValueError, 'boot report'):
                k0_install.build(source, loader, digest, f.key, signer, root / 'invalid')
            # Tablets with k0 2026.12.21 keep its version 1 installer.
            with old_report:
                k0_install.build(source, loader, digest, f.key, signer, root / 'initial.k0')
            body = bytearray((root / 'initial.k0').read_bytes()[:-64])
            self.assertEqual(body[:8], b'K0INIT\2\0')
            (root / 'small.k0').write_bytes((root / 'initial.k0').read_bytes())
            body[6] = 1
            (root / 'initial.k0').write_bytes(test_k0.k0.sign(bytes(body), signer, root))
            pub = root / 'app.pub'
            pub.write_bytes(key)
            for n, length in enumerate([2560, 80], 1):
                code = struct.pack('<I', length) + bytes(length - 36) + key
                meta.update(size=length, version='2026.12.21.' + str(n),
                            sha256=sha256(code).hexdigest(), max_payload=65536,
                            boot_report=k0_lnx.REPORT)
                package = root / 'release.zip'
                with zipfile.ZipFile(package, 'w') as bundle:
                    bundle.writestr('k0.template', code)
                    bundle.writestr('k0.json', json.dumps(meta))
                data = package.read_bytes()
                checksum = sha256(data).hexdigest()
                k0_loader.build(package, checksum, pub, signer, root / f'loader{n}.k0')
                expected = k0_lnx.compose(image, data, checksum, key)
                (root / f'expected{n}').write_bytes(expected)
            k0_install.build(source, package, checksum, f.key, signer, root / 'current.k0')
        tests = Path(__file__).parent.resolve()
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                        tests.parent / 'rootfs/apps/mipad-manager', tests / 'k0_first.cpp',
                        '-o', root / 'verify', *shlex.split(flags), *test_k0.k0.fdt_flags()], check=True)
        for count, mirror, valid in ((29, 8183, True), (29, 8159, True),
                                     (29, 8158, False), (29, 8184, False), (29, 0xffffffff, False)):
            with self.subTest(count=count, mirror=mirror):
                gpt(root, count, mirror)
                subprocess.run([root / 'verify', root, 'valid' if valid else 'invalid'], check=True)
        gpt(root)
        subprocess.run([root / 'verify', root], check=True)
        # Install the current loader directly. Its APP report uses the same rules.
        for name in ('stage', 'pending', 'backup', 'media', 'proofs', 'keep'):
            path = root / name
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
        (root / 'current.k0').replace(root / 'initial.k0')
        (root / 'expected2').replace(root / 'expected')
        (root / 'expected2').write_bytes((root / 'expected').read_bytes())
        subprocess.run([root / 'verify', root], check=True)
