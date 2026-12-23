#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Sign a local loader replacement for one verified Mocha LNX image."""
import argparse
from datetime import date
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import zipfile

import bootimg
import component
import k0
import k0_lnx


def version(value, dev):
    match = re.fullmatch(r'(\d{4}\.\d{2}\.\d{2})(?:\.([1-9][0-9]*))?(-dev\.[0-9a-f]{8})?',
                         value, re.ASCII)
    if not match or len(value) >= 32 or (match[3] and not dev):
        raise ValueError('Invalid k0 version for this profile')
    return date.fromisoformat(match[1].replace('.', '-')), int(match[2] or 0)


def replacement(fallback, public, old, new, old_sha, new_sha):
    dev = fallback[64:576].split(b'\0', 1)[0] == bootimg.DEBIAN_ARGS.encode()

    def prepare(archive, checksum):
        image = k0_lnx.compose(fallback, archive, checksum, public)
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            meta = json.loads(bundle.read('k0.json'))
        size = meta['size']
        kernel, ramdisk = struct.unpack_from('<I4xI', image, 8)
        tail = 2048 + ((kernel + 2047) & ~2047)
        return meta, image, image[tail:tail + ramdisk], image[2048:2048 + size]

    before, src, tail, previous = prepare(old, old_sha)
    after, dst, next_tail, template = prepare(new, new_sha)
    if after.get('boot_report') != k0_lnx.REPORT:
        raise ValueError('Expected a loader with the current boot report')
    v1, v2 = before['version'], after['version']
    a, b = version(v1, dev), version(v2, dev)
    if b < a or (b == a and not (dev and '-dev.' in v1 and v1 != v2)):
        raise ValueError('Expected a new loader version')
    if previous == template or src == dst or tail != next_tail:
        raise ValueError('Expected a different loader with an unchanged ramdisk')
    # Both boot images were rebuilt from the same standalone kernel. Only
    # the new prefix and Android image ID are needed on the tablet. Manager
    # changes the size of the boot report itself and checks the result.
    record = struct.pack('<8s32s32s5I32s32s32s32s32s', b'K0SWAP\2\0',
                         v1.encode(), v2.encode(), dev, len(previous), before['size_word'],
                         len(template), after['size_word'], public, sha256(fallback).digest(),
                         sha256(src).digest(), sha256(dst).digest(), dst[576:608])
    if len(record) + len(template) + 64 > 4 << 20:
        raise ValueError('Loader update too large')
    return record + template


def build(fallback, public_key, old, new, old_sha, new_sha, signer, output):
    component.check_signer(signer)
    body = replacement(fallback.read_bytes(), public_key.read_bytes(), old.read_bytes(),
                       new.read_bytes(), old_sha, new_sha)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / 'replacement.k0'
        path.write_bytes(k0.sign(body, signer, Path(tmp)))
        os.link(path, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('fallback', 'public_key', 'old', 'new', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--old-sha', required=True)
    parser.add_argument('--new-sha', required=True)
    parser.add_argument('--signer', required=True, type=Path)
    build(**vars(parser.parse_args()))
