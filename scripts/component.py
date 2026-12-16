#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare one signed GitHub release locally. No upload or device access."""
import argparse
import base64
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile

import bootimg

PUBLIC = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager/release.pub'
MESA = ('libegl-mesa0', 'libgbm1', 'libgl1-mesa-dri', 'libglx-mesa0', 'mesa-libgallium')
OWNER = 'arttttt'
KEY = Path.home() / '.config/smokemainline/release-ed25519.pem'
ARTIFACT = {'kernel': 'kernel.zip', 'manager': 'mipad-manager.deb', 'mesa': 'mesa.zip',
            'debian': 'SmokeMainline-mocha.zip'}


def repository(kind):
    return OWNER + ('/SmokeMesa' if kind == 'mesa' else '/SmokeMainline')


def prefix(kind):
    return '' if kind == 'mesa' else kind + '-'


def calendar_version(kind, tag):
    version = tag.removeprefix(prefix(kind))
    if not tag.startswith(prefix(kind)) or not re.fullmatch(
            r'[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:\.[1-9][0-9]*)?', version):
        raise ValueError(f'Invalid {kind} tag: {tag}')
    date.fromisoformat(version[:10].replace('.', '-'))
    return version


def asset_url(kind, tag, name):
    return f'https://github.com/{repository(kind)}/releases/download/{tag}/{name}'


def package_version(path, name):
    """Read the control record from our xz-compressed armhf .deb on macOS."""
    with path.open('rb') as deb:
        if deb.read(8) != b'!<arch>\n':
            raise ValueError(f'Invalid Debian package: {name}')
        for _ in range(2):
            header = deb.read(60)
            size = int(header[48:58])
            if not 0 < size < 1024 * 1024:
                raise ValueError('Invalid control member size')
            data = deb.read(size)
            if header[:16].strip().rstrip(b'/') == b'control.tar.xz':
                break
            deb.read(size % 2)
        else:
            raise ValueError('Expected control.tar.xz')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as ar:
        record = ar.extractfile('./control').read().decode()
    fields = dict(line.split(': ', 1) for line in record.splitlines()
                  if ': ' in line and not line.startswith(' '))
    if (fields['Package'] != name or fields['Architecture'] != 'armhf' or
            (name in MESA and fields.get('Source') != 'smokemesa')):
        raise ValueError(f'Unexpected package metadata: {name}')
    return fields['Version']


def verify_catalog(blob, kind):
    if not 0 < len(blob) < 8192:
        raise ValueError('Unexpected manifest size')
    envelope = json.loads(blob)
    raw = envelope['payload'].encode()
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / 'sig'
        sig.write_bytes(base64.b64decode(envelope['signature'], validate=True))
        msg = Path(tmp) / 'payload'
        msg.write_bytes(raw)
        subprocess.run(['openssl', 'pkeyutl', '-verify', '-rawin', '-pubin', '-inkey', PUBLIC,
                        '-in', msg, '-sigfile', sig], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    doc = json.loads(raw)
    version = calendar_version(kind, doc['tag'])
    if (doc['component'] != kind or doc['device'] != 'mocha' or doc['system'] != 'smokemainline-armhf-v1'
            or doc['url'] != asset_url(kind, doc['tag'], ARTIFACT[kind])
            or not re.fullmatch('[a-f0-9]{64}', doc['sha256'])
            or not 0 < doc['size'] <= 128 * 1024 * 1024
            or not 0 < doc['sequence'] < 2**31
            or not re.fullmatch(r'[a-zA-Z0-9.+:~-]+', doc['version'])
            or not re.fullmatch(r'\*|[a-zA-Z0-9.+:~-]+', doc['peer'])
            or (kind == 'manager' and (doc['version'] != version or doc['peer'] != '*'))):
        raise ValueError('Invalid release manifest')
    return doc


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
                versions.add(package_version(package, name))
                archive.write(checked(source, package.name), name + '.deb')
        version, = versions
    else:
        if kind == 'kernel':
            asset = directory / 'kernel.zip'
            version = package_version(checked(source, 'smokemainline-kernel.deb'), 'smokemainline-kernel')
            if checked(source, 'kernel-release').read_text().strip() != version:
                raise ValueError('Kernel module version mismatch')
            with zipfile.ZipFile(asset, 'x') as archive:
                archive.writestr('boot.img', kernel_image(source))
                modules = 'smokemainline-kernel.deb'
                archive.write(checked(source, modules), modules)
        else:
            version = package_version(checked(source, 'mipad-manager.deb'), 'mipad-manager')
            asset = directory / 'mipad-manager.deb'
            shutil.copyfile(checked(source, asset.name), asset)
    return version, asset


def check_signer(key):
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise ValueError('Expected an owner-only signing key on the Mac (mode 0600)')
    pub = subprocess.check_output(['openssl', 'pkey', '-in', key, '-pubout', '-passin', 'pass:'],
                                  stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if pub.strip() != PUBLIC.read_bytes().strip():
        raise ValueError('Signing key does not match the manager public key')


def prepare(args):
    if args.component not in ('manager', 'kernel', 'mesa'):
        raise ValueError('Unknown component')
    check_signer(args.key)
    args.output.mkdir(parents=True, exist_ok=True)
    tag = args.tag
    release = calendar_version(args.component, tag)
    target = args.output / tag
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=args.output) as tmp:
        directory = Path(tmp) / tag
        directory.mkdir()
        version, asset = pack(args, directory)
        if args.component == 'manager' and version != release:
            raise ValueError('Manager package version must match its tag')
        payload = json.dumps({
            'tag': tag,
            'component': args.component, 'version': version, 'sequence': args.sequence,
            'device': 'mocha', 'system': 'smokemainline-armhf-v1', 'peer': args.peer,
            'size': asset.stat().st_size, 'sha256': digest(asset),
            'url': asset_url(args.component, tag, asset.name),
        }, sort_keys=True, separators=(',', ':'))
        message = Path(tmp) / 'payload'
        message.write_text(payload)
        signature = Path(tmp) / 'signature'
        cmd = ['openssl', 'pkeyutl', '-rawin', '-in', message]
        subprocess.run(cmd + ['-sign', '-inkey', args.key, '-passin', 'pass:', '-out', signature],
                       stdin=subprocess.DEVNULL, check=True)
        catalog = {'payload': payload, 'signature': base64.b64encode(signature.read_bytes()).decode()}
        (directory / 'latest.json').write_text(json.dumps(catalog) + '\n')
        verify_catalog((directory / 'latest.json').read_bytes(), args.component)
        directory.rename(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('component', choices=('kernel', 'mesa', 'manager'))
    parser.add_argument('tag', help='Calendar tag including the component prefix if applicable')
    parser.add_argument('sequence', type=int, help='Increasing number within this channel')
    parser.add_argument('source', type=Path, help='Debian candidate or SmokeMesa package directory')
    parser.add_argument('output', type=Path)
    parser.add_argument('--peer', default='*', help='Required version of the other graphics/kernel component')
    parser.add_argument('--key', type=Path, default=KEY)
    args = parser.parse_args()
    if not 0 < args.sequence < 2**31 or (args.component == 'manager' and args.peer != '*'):
        parser.error('Invalid sequence or peer version')
    print(prepare(args))


if __name__ == '__main__':
    main()
