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

PUBLIC = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager/data/release.pub'
MESA = ('libegl-mesa0', 'libgbm1', 'libgl1-mesa-dri', 'libglx-mesa0', 'mesa-libgallium')
OWNER = 'arttttt'
KEY = Path.home() / '.config/smokemainline/release-ed25519.pem'
SYSTEM = 'smokemainline-system'
ARTIFACT = {'system': SYSTEM + '.deb', 'kernel': 'kernel.zip', 'manager': 'mipad-manager.deb', 'mesa': 'mesa.zip',
            'debian': 'SmokeMainline-mocha.zip', 'k0': 'k0.json'}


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


def deb_member(path, member, limit):
    """Read one bounded ar member from our armhf packages on macOS."""
    with path.open('rb') as deb:
        if deb.read(8) != b'!<arch>\n':
            raise ValueError(f'Invalid Debian package: {path.name}')
        for expected in (b'debian-binary', b'control.tar.xz', b'data.tar.xz'):
            header = deb.read(60)
            if header[58:] != b'`\n' or header[:16].strip().rstrip(b'/') != expected:
                raise ValueError(f'Expected {expected!r}')
            size = int(header[48:58])
            if not 0 < size <= limit:
                raise ValueError('Unexpected package member size')
            if expected == member:
                data = deb.read(size)
                if len(data) != size:
                    raise ValueError('Truncated package member')
                return data
            deb.seek(size + size % 2, 1)
    raise ValueError(f'Missing {member!r}')


def package_version(path, name):
    data = deb_member(path, b'control.tar.xz', 1024 * 1024)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as ar:
        record = ar.extractfile('./control').read().decode()
    fields = dict(line.split(': ', 1) for line in record.splitlines()
                  if ': ' in line and not line.startswith(' '))
    if (fields['Package'] != name or fields['Architecture'] != 'armhf' or
            (name in MESA and fields.get('Source') != 'smokemesa') or
            (name.startswith(SYSTEM) and fields.get('Source') != SYSTEM)):
        raise ValueError(f'Unexpected package metadata: {name}')
    return fields['Version']


def validate_changes(changes):
    if not isinstance(changes, dict) or set(changes) != {'en', 'ru'}:
        raise ValueError('Provide English and Russian release notes under en and ru')
    for lang, items in changes.items():
        if not isinstance(items, list) or not items or not all(
                isinstance(item, str) and item.strip() == item and item and item.isprintable()
                for item in items):
            raise ValueError(f'Expected a list of non-empty single-line entries for {lang}')
    if len(json.dumps(changes, ensure_ascii=False).encode()) > 5000:
        raise ValueError('Shorten the release notes to 5000 UTF-8 bytes')
    return changes


def read_changes(tag, path=None, interactive=False):
    default = Path(__file__).resolve().parents[1] / 'rootfs/apps/mipad-manager/history' / (tag + '.json')
    if not path and not default.exists():
        if interactive:
            return validate_changes({lang: [input(f'{tag} — what changed ({lang})? ').strip()]
                                     for lang in ('en', 'ru')})
        raise ValueError(f'Add release notes to releases/{tag}.json or pass --notes FILE')
    return validate_changes(json.loads((path or default).read_text(encoding='utf-8')))


def system_packages(items):
    if not isinstance(items, list):
        raise ValueError('Missing system package list')
    index = {}
    for item in items:
        name, version = item['name'], item['version']
        if not re.fullmatch(r'smokemainline-system-[a-z0-9][a-z0-9-]*', name) or name in index:
            raise ValueError(f'Unexpected or duplicate system package: {name}')
        if version != 'remove':
            calendar_version('system', 'system-' + version)
            if not (0 < item['size'] <= 128 * 1024 * 1024 and re.fullmatch('[a-f0-9]{64}', item['sha256'])):
                raise ValueError('Invalid system package metadata')
        index[name] = item
    return index


def pack_system(source, directory, version):
    records = []
    packages = checked(source, 'packages').read_text().splitlines()
    if not packages or packages[0] != f'{SYSTEM} {version}':
        raise ValueError('System inventory must match its tag')
    for row in packages[1:]:
        name, release = row.split()
        if not re.fullmatch(r'smokemainline-system-[a-z0-9][a-z0-9-]*', name):
            raise ValueError('Invalid system package name')
        record = {'name': name, 'version': release}
        if release != 'remove':
            deb = checked(source, name + '.deb')
            if package_version(deb, name) != release:
                raise ValueError('System package version mismatch')
            record.update(size=deb.stat().st_size, sha256=digest(deb))
            shutil.copyfile(deb, directory / deb.name)
        records.append(record)
    system_packages(records)
    return records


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
    if 'changes' in doc:
        validate_changes(doc['changes'])
    version = calendar_version(kind, doc['tag'])
    if (doc['component'] != kind or doc['device'] != 'mocha' or doc['system'] != 'smokemainline-armhf-v1'
            or doc['url'] != asset_url(kind, doc['tag'], ARTIFACT[kind])
            or not re.fullmatch('[a-f0-9]{64}', doc['sha256'])
            or not 0 < doc['size'] <= 128 * 1024 * 1024
            or not 0 < doc['sequence'] < 2**31
            or not re.fullmatch(r'[a-zA-Z0-9.+:~-]+', doc['version'])
            or not re.fullmatch(r'\*|[a-zA-Z0-9.+:~-]+', doc['peer'])
            or (kind in ('manager', 'system', 'k0') and (doc['version'] != version or doc['peer'] != '*'))):
        raise ValueError('Invalid release manifest')
    if kind == 'system':
        system_packages(doc['packages'])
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
    kernel_sections(image)
    return image


def kernel_sections(image, command_line=bootimg.PUBLIC_ARGS):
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
    bootimg.verify(image, *parts, command_line)
    bootimg.validate_payloads(parts[0], parts[2])
    return parts


def pack(args, directory):
    kind = args.component
    source = args.source
    if kind == 'k0':
        asset = directory / ARTIFACT[kind]
        version = calendar_version(kind, args.tag)
        index = {}
        for image, (original, record) in args.loaders.items():
            path = directory / (image + '.k0')
            shutil.copyfile(original, path)
            if digest(path) != record['sha256'] or path.stat().st_size != record['size']:
                raise ValueError('Loader changed after inspection')
            index[image] = record
        asset.write_text(json.dumps(index, sort_keys=True, separators=(',', ':')) + '\n')
        if asset.stat().st_size > 65536:
            raise ValueError('Loader index too large')
    elif kind == 'mesa':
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
            asset = directory / ARTIFACT[kind]
            version = package_version(checked(source, asset.name), asset.stem)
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
    if args.component not in ('manager', 'kernel', 'mesa', 'system', 'k0'):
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
        if args.component in ('manager', 'system', 'k0') and version != release:
            raise ValueError('Package version must match its tag')
        extra = {'packages': pack_system(args.source, directory, version)} if args.component == 'system' else {}
        payload = json.dumps({
            'tag': tag, 'changes': validate_changes(args.changes), **extra,
            'component': args.component, 'version': version, 'sequence': args.sequence,
            'device': 'mocha', 'system': 'smokemainline-armhf-v1', 'peer': args.peer,
            'size': asset.stat().st_size, 'sha256': digest(asset),
            'url': asset_url(args.component, tag, asset.name),
        }, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        message = Path(tmp) / 'payload'
        message.write_text(payload)
        signature = Path(tmp) / 'signature'
        cmd = ['openssl', 'pkeyutl', '-rawin', '-in', message]
        subprocess.run(cmd + ['-sign', '-inkey', args.key, '-passin', 'pass:', '-out', signature],
                       stdin=subprocess.DEVNULL, check=True)
        catalog = {'payload': payload, 'signature': base64.b64encode(signature.read_bytes()).decode()}
        (directory / 'latest.json').write_text(json.dumps(catalog, ensure_ascii=False) + '\n', encoding='utf-8')
        verify_catalog((directory / 'latest.json').read_bytes(), args.component)
        directory.rename(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('component', choices=('kernel', 'mesa', 'manager', 'system'))
    parser.add_argument('tag', help='Calendar tag including the component prefix if applicable')
    parser.add_argument('sequence', type=int, help='Increasing number within this channel')
    parser.add_argument('source', type=Path, help='Debian candidate or SmokeMesa package directory')
    parser.add_argument('output', type=Path)
    parser.add_argument('--peer', default='*', help='Required version of the other graphics/kernel component')
    parser.add_argument('--key', type=Path, default=KEY)
    parser.add_argument('--notes', type=Path, help='JSON release notes in English and Russian')
    args = parser.parse_args()
    if not 0 < args.sequence < 2**31 or (args.component in ('manager', 'system') and args.peer != '*'):
        parser.error('Invalid sequence or peer version')
    calendar_version(args.component, args.tag)
    args.changes = read_changes(args.tag, args.notes)
    print(prepare(args))


if __name__ == '__main__':
    main()
