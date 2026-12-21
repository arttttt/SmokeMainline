# SPDX-License-Identifier: GPL-2.0-only
"""Cross-check local k0 replacement against the independent boot image composer."""
from hashlib import sha256
import json
from pathlib import Path
import shlex
import struct
import subprocess
import unittest
from unittest.mock import patch
import zipfile

import test_k0
from test_bootimg import image_fixture
import k0_update


class LoaderUpdate(unittest.TestCase):
    def test_transition(self):
        f = test_k0.Staging()
        f.setUp()
        self.addCleanup(f.doCleanups)
        root = f.root
        signer = root / 'sign'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'Ed25519', '-out', signer], check=True)

        def public(key, form='DER'):
            return subprocess.check_output(['openssl', 'pkey', '-in', key, '-pubout', '-outform', form])

        key = public(f.key)[-32:]
        (root / 'app.pub').write_bytes(key)
        (root / 'sign.pub').write_bytes(public(signer)[-32:])
        pem = root / 'manager.pem'
        pem.write_bytes(public(signer, 'PEM'))

        def archive(name, version, size):
            path = root / name
            template = struct.pack('<I', size) + bytes(size - 36) + key
            with zipfile.ZipFile(path, 'w') as bundle:
                bundle.writestr('k0.template', template)
                bundle.writestr('k0.json', json.dumps(dict(
                    board='mocha', target='armv7a-none-eabi', version=version,
                    features=['firmware', 'mocha', 'handoff', 'split', 'verify', 'ext4', 'storage'],
                    size=size, size_word=0, sha256=sha256(template).hexdigest(), max_payload=65536)))
            return path, sha256(path.read_bytes()).hexdigest()

        tests = Path(__file__).parent.resolve()
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'openssl'], text=True)
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                        tests.parent / 'rootfs/apps/mipad-manager', tests / 'k0_update.cpp',
                        '-o', root / 'verify', *shlex.split(flags), *test_k0.k0.fdt_flags()], check=True)
        fallback = root / 'boot.img'
        out = root / 'update.k0'
        image = bytes(image_fixture(k0_update.bootimg.PUBLIC_ARGS)[0])
        fallback.write_bytes(image)
        # Keep the fallback DT fixed while comparing template sizes.
        run = subprocess.run
        def dt(args, **kw):
            if args[0] != 'fdtput':
                return run(args, **kw)

        with patch.object(k0_update.component, 'PUBLIC', pem), patch('subprocess.run', dt):
            for before, after in [(64, 4096), (4096, 64)]:
                old, a = archive('old.zip', '2026.12.20.2', before)
                new, b = archive('new.zip', '2026.12.20.10', after)
                compose = k0_update.k0_lnx.compose
                (root / 'previous').write_bytes(compose(image, old.read_bytes(), a, key))
                (root / 'next').write_bytes(compose(image, new.read_bytes(), b, key))
                with self.assertRaises(ValueError):
                    k0_update.build(fallback, root / 'app.pub', new, old, b, a, signer, out)
                with self.assertRaises(ValueError):
                    k0_update.build(fallback, root / 'app.pub', old, new, a, a, signer, out)
                k0_update.build(fallback, root / 'app.pub', old, new, a, b, signer, out)
                run([root / 'verify', root], check=True)
                out.unlink()
