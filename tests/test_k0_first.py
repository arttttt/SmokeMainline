# SPDX-License-Identifier: GPL-2.0-only
"""Cross-check an installation composed on the tablet, without disks or root."""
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
        pub = root / 'app.pub'
        pub.write_bytes(key)
        image = zipfile.ZipFile(source / 'kernel.zip').read('boot.img')
        (root / 'boot.img').write_bytes(image)
        (root / 'old').write_bytes(image + bytes(8192))
        test_k0.k0.stage(root / 'current', f.key, 1, source)

        def package(name, length, version, report=k0_lnx.REPORT, logo=True):
            code = struct.pack('<I', length) + bytes(length - 36) + key
            features = ['firmware', 'mocha', 'handoff', 'split', 'verify', 'ext4']
            with zipfile.ZipFile(root / name, 'w') as archive:
                archive.writestr('k0.template', code)
                archive.writestr('k0.json', json.dumps(dict(
                    board='mocha', target='armv7a-none-eabi', version=version,
                    features=features + ['display', 'logo'] * logo, boot_report=report,
                    size=length, size_word=0, sha256=sha256(code).hexdigest(), max_payload=65536)))
            data = (root / name).read_bytes()
            digest = sha256(data).hexdigest()
            return code, digest, k0_lnx.compose(image, data, digest, key)

        with patch.object(k0_loader.component, 'PUBLIC', pem):
            for n, (length, version) in enumerate([(64, '2026.12.20'), (2560, '2026.12.21.1'),
                                                   (80, '2026.12.21.2')]):
                _, digest, expected = package('k0.zip', length, version)
                (root / f'expected{n}').write_bytes(expected)
                k0_loader.build(root / 'k0.zip', digest, pub, signer, root / f'loader{n}.k0')
            _, digest, expected = package('k0.zip', 64, '2026.12.20', logo=False)
            (root / 'expected-plain').write_bytes(expected)
            k0_loader.build(root / 'k0.zip', digest, pub, signer, root / 'loader-plain.k0')

        # Tablets that installed k0 before 2026.12.23.2 keep a signed installer.
        records = (root / 'current/k0-working.bin').read_bytes()
        for n, report in ((1, k0_lnx.OLD_REPORT), (2, k0_lnx.REPORT)):
            code, _, wrapped = package('k0.zip', 64, '2026.12.20', report)
            (root / f'expected-legacy{n}').write_bytes(wrapped)
            size, ramdisk, tree = (struct.unpack_from('<I', wrapped, at)[0] for at in (8, 16, 40))
            offset = 2048 + sum((part + 2047) & ~2047 for part in (size, ramdisk))
            body = struct.pack('<8s32sIIII32s32s32s', b'K0INIT' + bytes([n, 0]), b'2026.12.20', len(code), 0,
                               tree, len(image), sha256(image).digest(), sha256(wrapped).digest(), key)
            body += records + wrapped[:2048 + len(code)] + wrapped[offset:offset + tree]
            (root / f'legacy{n}.k0').write_bytes(test_k0.k0.sign(body, signer, root))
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
