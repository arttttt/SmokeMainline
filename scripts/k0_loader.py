#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Sign one public Mocha k0 template, independent of installed loader versions."""
import argparse
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import zipfile

import component
import k0
import k0_lnx
import k0_update


def build(package, checksum, public_key, signer, output):
    component.check_signer(signer)
    archive, public = package.read_bytes(), public_key.read_bytes()
    template, logo, report = k0_lnx.attach(archive, checksum, public, b'')
    if report != k0_lnx.REPORT:
        raise ValueError('Expected a loader with the current boot report')
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        meta = json.loads(bundle.read('k0.json'))
    k0_update.version(meta['version'], False)
    header = struct.pack('<8s32s32sIIII', b'K0LOAD\2\0', meta['version'].encode(), public,
                         meta['size_word'], len(template), meta['max_payload'], logo)
    if len(header) + len(template) + 64 > 4 << 20 or not any(public):
        raise ValueError('Invalid loader size or APP key')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / 'loader.k0'
        path.write_bytes(k0.sign(header + template, signer, Path(tmp)))
        os.link(path, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('package', 'public_key', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--checksum', required=True)
    parser.add_argument('--signer', required=True, type=Path)
    build(**vars(parser.parse_args()))
