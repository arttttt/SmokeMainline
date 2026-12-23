#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Sign one local first-install file for a specific stock SmokeMainline kernel."""
import argparse
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import zipfile

import component
import k0
import k0_lnx


def build(release, loader, checksum, app_key, signer, output):
    component.check_signer(signer)
    if output.exists() or output.is_symlink():
        raise ValueError('Use a new output file')
    archive = loader.read_bytes()
    if sha256(archive).hexdigest() != checksum:
        raise ValueError('Wrong k0 integration archive')
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        meta = json.loads(bundle.read('k0.json'))
    version = meta['version']
    if meta.get('boot_report', k0_lnx.OLD_REPORT) != k0_lnx.REPORT:
        raise ValueError('Expected a loader with the current boot report')
    if not re.fullmatch(r'[0-9][0-9A-Za-z._-]{0,30}', version):
        raise ValueError('Invalid loader version')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / 'stage'
        k0.stage(stage, app_key, 1, release)
        public = (stage / 'k0-public.raw').read_bytes()
        plan = (stage / 'APP/kernels/plan.bin').read_bytes()
        directory, kernel = (plan[n:n+64].rstrip(b'\0').decode('ascii') for n in (128, 192))
        kit = (stage / 'APP' / directory[1:] / 'kit.bin').read_bytes()
        proof = (stage / 'manager' / kernel).read_bytes()
        original = (release / 'kernel.zip').read_bytes()
        if sha256(original).digest() != plan[256:288]:
            raise ValueError('Kernel archive changed')
        with zipfile.ZipFile(io.BytesIO(original)) as source:
            image = source.read('boot.img')
        wrapped = k0_lnx.compose(image, archive, checksum, public)
        # Keep the original Android header fields, patched size word, template
        # and outer DTB. Reuse the exact signed kernel and ramdisk from LNX.
        template = wrapped[2048:2048 + meta['size']]
        offset = 2048 + sum((struct.unpack_from('<I', wrapped, pos)[0] + 2047) & ~2047
                            for pos in (8, 16))
        dtb = wrapped[offset:offset + struct.unpack_from('<I', wrapped, 40)[0]]
        header = struct.pack('<8s32sIIII32s32s32s', b'K0INIT\2\0', version.encode(), len(template),
                             meta['size_word'], len(dtb), len(image), sha256(image).digest(),
                             sha256(wrapped).digest(), public)
        body = header + plan + kit + proof + wrapped[:2048] + template + dtb
        if len(body) + 64 > 4 << 20:
            raise ValueError('First-install file too large')
        result = work / 'initial.k0'
        result.write_bytes(k0.sign(body, signer, work))
        os.link(result, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('loader', type=Path)
    parser.add_argument('checksum', help='trusted SHA-256 of the integration archive')
    parser.add_argument('output', type=Path)
    parser.add_argument('--app-key', required=True, type=Path)
    parser.add_argument('--signer', required=True, type=Path)
    build(**vars(parser.parse_args()))
