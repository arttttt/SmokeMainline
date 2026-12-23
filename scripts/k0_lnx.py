#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compose a working-only LNX model from a trusted k0 template and a v0 fallback."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

import bootimg
import component
import k0


# Loaders from 2026.12.21 and earlier declare no report. They use 128 bytes.
OLD_REPORT = {'version': 1, 'bytes': 128}
REPORT = {'version': 2, 'bytes': 176}


def attach(package, expected_sha256, public, kernel):
    """Treat the integration archive as data. Never execute its Python entry point."""
    if hashlib.sha256(package).hexdigest() != expected_sha256:
        raise ValueError('Untrusted k0 package')
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError('Duplicate k0 archive entries')
        meta = json.loads(archive.read('k0.json'))
        template = archive.read('k0.template')
    features = set(meta['features'])
    report = meta.get('boot_report', OLD_REPORT)
    if report not in (OLD_REPORT, REPORT):
        raise ValueError('Unsupported k0 boot report')
    if (meta['board'] != 'mocha' or meta['target'] != 'armv7a-none-eabi'
            or not {'firmware', 'mocha', 'handoff', 'split', 'verify', 'ext4'} <= features
            or 'trial-model' in features or len(public) != 32 or template.count(public) != 1):
        raise ValueError('Incompatible k0 board, boot features or APP key')
    size = len(template)
    word = meta['size_word']
    total = size + len(kernel)
    if (size != meta['size'] or size % 8 or not 0 <= word <= size - 4 or word % 4
            or hashlib.sha256(template).hexdigest() != meta['sha256']
            or struct.unpack_from('<I', template, word)[0] != size
            or not total <= meta['max_payload'] <= 22 * 1024 * 1024 - 128 * 1024):
        raise ValueError('Bad k0 template or kernel size')
    payload = template[:word] + struct.pack('<I', total) + template[word + 4:] + kernel
    return payload, 'logo' in features, report


def compose(image, package, expected_sha256, public):
    cmdline = image[64:576].split(b'\0', 1)[0].decode('ascii')
    if cmdline not in (bootimg.PUBLIC_ARGS, bootimg.DEBIAN_ARGS):
        raise ValueError('Unsupported fallback profile')
    dev = cmdline == bootimg.DEBIAN_ARGS
    kernel, initrd, tree = component.kernel_sections(image, cmdline)
    payload, logo, report = attach(package, expected_sha256, public, kernel)
    with tempfile.TemporaryDirectory() as tmp:
        dt = Path(tmp) / 'board.dtb'
        dt.write_bytes(tree)
        k0.check_tree(dt, dev)

        def put(kind, name, *values):
            subprocess.run(['fdtput', '-t', kind, dt, '/chosen', name, *values], check=True)

        put('s', 'k0,boot-source', 'APP', '/kernels/plan.bin')
        put('x', 'k0,signed-plan')
        put('x', 'k0,handoff', '2')
        put('x', 'k0,boot-result', *(['0'] * (report['bytes'] // 4)))
        # A display-only build rejects the logo request before reading APP.
        if logo:
            put('x', 'k0,display', '3')
        if dev:
            put('s', 'k0,profile', 'dev')
        tree = dt.read_bytes()

    page = bootimg.PAGE
    header = bytearray(image[:page])
    struct.pack_into('<I', header, 8, len(payload))
    struct.pack_into('<I', header, 40, len(tree))
    identity = hashlib.sha1()
    result = bytearray()
    for part in (payload, initrd, b'', tree):
        identity.update(part)
        identity.update(struct.pack('<I', len(part)))
        result.extend(part)
        result.extend(bytes(-len(part) % page))
    header[576:608] = identity.digest().ljust(32, b'\0')
    output = bytes(header + result)
    bootimg.verify(output, payload, initrd, tree, cmdline)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fallback', type=Path)
    parser.add_argument('package', type=Path)
    parser.add_argument('sha256', help='trusted SHA-256 of the integration ZIP')
    parser.add_argument('public_key', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = compose(args.fallback.read_bytes(), args.package.read_bytes(), args.sha256,
                   args.public_key.read_bytes())
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        path = Path(temp) / 'LNX.img'
        path.write_bytes(data)
        os.link(path, args.output)
