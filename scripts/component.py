#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare one signed GitHub release locally. No upload or device access."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zipfile

import bootimg

PUBLIC = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager/release.pub'
MESA = ('libegl-mesa0', 'libgbm1', 'libgl1-mesa-dri', 'libglx-mesa0', 'mesa-libgallium')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked(directory, name):
    if Path(name).name != name:
        raise ValueError('Expected a file name')
    paths = {}
    for entry in (directory / 'SHA256SUMS').read_text().splitlines():
        sha, filename = entry.split(maxsplit=1)
        paths[filename.removeprefix('*').removeprefix('./')] = sha
    file = directory / name
    if paths[name] != digest(file):
        raise ValueError(f'Checksum failed for {file}')
    return file


def kernel_image(directory):
    """Validate the three independently loadable sections before signing."""
    image = checked(directory, 'boot.img').read_bytes()
    if not bootimg.PAGE <= len(image) <= bootimg.MAX_SIZE:
        raise ValueError('Unexpected kernel image size')
    kernel, _, ramdisk, _, second, _, _, page, tree = struct.unpack_from('<9I', image, 8)
    if page != bootimg.PAGE or second or not all((kernel, ramdisk, tree)):
        raise ValueError('Expected a separate kernel, initramfs and DTB')
    parts = []
    offset = page
    for size in (kernel, ramdisk, tree):
        parts.append(image[offset:offset + size])
        offset += (size + page - 1) // page * page
    bootimg.verify(image, *parts, bootimg.PUBLIC_ARGS)
    bootimg.validate_payloads(parts[0], parts[2])
    return image


def pack(args, directory):
    kind = args.component
    source = args.source
    if kind == 'mesa':
        if len(list(source.glob('*.deb'))) != len(MESA):
            raise ValueError('Expected five SmokeMesa packages')
        versions = set()
        asset = directory / 'mesa.zip'
        with zipfile.ZipFile(asset, 'x') as archive:
            for name in MESA:
                package, = source.glob(name + '_*_armhf.deb')
                versions.add(package.name.split('_')[1])
                archive.write(checked(source, package.name), name + '.deb')
        version, = versions
    else:
        packages = {}
        for entry in checked(source, 'packages.tsv').read_text().splitlines():
            name, number, _ = entry.split('\t', 2)
            packages[name] = number
        if kind == 'kernel':
            asset = directory / 'kernel.zip'
            version = packages['smokemainline-kernel']
            if checked(source, 'kernel-release').read_text().strip() != version:
                raise ValueError('Kernel module version mismatch')
            with zipfile.ZipFile(asset, 'x') as archive:
                archive.writestr('boot.img', kernel_image(source))
                modules = 'smokemainline-kernel.deb'
                archive.write(checked(source, modules), modules)
        else:
            version = packages['mipad-manager']
            asset = directory / 'mipad-manager.deb'
            shutil.copyfile(checked(source, asset.name), asset)
    return version, asset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('component', choices=('kernel', 'mesa', 'manager'))
    parser.add_argument('sequence', type=int, help='Increasing number within this channel')
    parser.add_argument('source', type=Path, help='Debian candidate or SmokeMesa package directory')
    parser.add_argument('output', type=Path)
    parser.add_argument('--peer', default='*', help='Required version of the other graphics/kernel component')
    parser.add_argument('--key', type=Path, default=Path.home() / '.config/smokemainline/release-ed25519.pem')
    args = parser.parse_args()
    if not 0 < args.sequence < 2**31 or (args.component == 'manager' and args.peer != '*'):
        parser.error('Invalid sequence or peer version')
    if args.key.stat().st_mode & 0o077:
        parser.error('Only the owner may access the private key')
    args.output.mkdir(parents=True, exist_ok=True)
    tag = f'{args.component}-{args.sequence}'
    target = args.output / tag
    if target.exists():
        parser.error(f'{target} already exists')
    repo = 'SmokeMesa' if args.component == 'mesa' else 'SmokeMainline'
    with tempfile.TemporaryDirectory(dir=args.output) as tmp:
        directory = Path(tmp) / tag
        directory.mkdir()
        version, asset = pack(args, directory)
        payload = json.dumps({
            'component': args.component, 'version': version, 'sequence': args.sequence,
            'device': 'mocha', 'system': 'smokemainline-armhf-v1', 'peer': args.peer,
            'size': asset.stat().st_size, 'sha256': digest(asset),
            'url': f'https://github.com/arttttt/{repo}/releases/download/{tag}/{asset.name}',
        }, sort_keys=True, separators=(',', ':'))
        message = Path(tmp) / 'payload'
        message.write_text(payload)
        signature = Path(tmp) / 'signature'
        cmd = ['openssl', 'pkeyutl', '-rawin', '-in', message]
        subprocess.run(cmd + ['-sign', '-inkey', args.key, '-out', signature], check=True)
        subprocess.run(cmd + ['-verify', '-pubin', '-inkey', PUBLIC, '-sigfile', signature], check=True)
        catalog = {'payload': payload, 'signature': base64.b64encode(signature.read_bytes()).decode()}
        (directory / 'latest.json').write_text(json.dumps(catalog) + '\n')
        directory.rename(target)
    print(target)


if __name__ == '__main__':
    main()
