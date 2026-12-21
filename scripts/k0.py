#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Stage signed k0 v1 plans and matching Linux modules in a new host directory."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import shlex
import stat
import struct
import subprocess
import tarfile
import tempfile
import zipfile

import bootimg
import component

PROFILE = struct.pack('<32s32s', b'mocha', b'smokemainline-armhf-v1')
SECTIONS = ('zImage', 'initramfs.cpio.gz', 'board.dtb')
PACKAGE = 'smokemainline-kernel'


def identifier(name):
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}', name):
        raise ValueError(f'Unsupported k0 identifier: {name}')
    return name.encode('ascii')


def fdt_flags():
    flags = subprocess.run(['pkg-config', '--cflags', '--libs', 'libfdt'],
                           capture_output=True, text=True)
    return shlex.split(flags.stdout) if not flags.returncode else ['-lfdt']


def check_tree(path, dev):
    """Match the memory, PSCI and console constraints of the Mocha port."""
    def get(option, node, *prop):
        return subprocess.check_output(['fdtget', option, path, node, *prop], text=True).split()

    tree = path.read_bytes()
    if tree[16:20] != struct.pack('>I', 40) or tree[40:56] != bytes(16):
        raise ValueError('Unexpected DT reservation map')
    if get('-p', '/chosen') != (['stdout-path'] if dev else []):
        raise ValueError('Unexpected /chosen properties')
    # k0 expects END_NODE here. A live framebuffer belongs to the final
    # handoff tree, never to the signed input (even when disabled).
    if get('-l', '/chosen'):
        raise ValueError('Unexpected /chosen child nodes')
    with tempfile.TemporaryDirectory() as work:
        checker = Path(work) / 'kernel-tree'
        subprocess.run(['c++', '-std=c++17', Path(__file__).with_name('kernel_tree.cpp'),
                        '-o', checker, *fdt_flags()], check=True)
        if subprocess.run([checker, path]).returncode:
            raise ValueError('Invalid kernel tree or framebuffer reference')
    if dev and get('-ts', '/chosen', 'stdout-path') != ['serial0:115200n8']:
        raise ValueError('Unexpected development console')
    if [n for n in get('-l', '/') if n == 'memory' or n.startswith('memory@')] != ['memory@80000000']:
        raise ValueError('Unexpected memory banks')
    if sorted(get('-l', '/reserved-memory')) != ['ramoops@fd400000', 'reserved@fd4c0000']:
        raise ValueError('Unexpected reserved memory')
    for node, prop, expected in (
        ('/', 'compatible', 'xiaomi,mocha nvidia,tegra124'),
        ('/memory@80000000', 'device_type', 'memory'),
        ('/psci', 'compatible', 'arm,psci-0.2'), ('/psci', 'method', 'smc')
    ):
        if get('-ts', node, prop) != expected.split():
            raise ValueError(f'Unexpected {node} {prop}')
    for node in ('/', '/reserved-memory'):
        for prop in ('#address-cells', '#size-cells'):
            if get('-tx', node, prop) != ['2']:
                raise ValueError(f'Unexpected {node} {prop}')
    if get('-tx', '/reserved-memory', 'ranges'):
        raise ValueError('Unexpected reserved memory ranges')
    for node, start, size in (('/memory@80000000', '80000000', '80000000'),
                              ('/reserved-memory/ramoops@fd400000', 'fd400000', 'c0000'),
                              ('/reserved-memory/reserved@fd4c0000', 'fd4c0000', '140000')):
        if get('-tx', node, 'reg') != ['0', start, '0', size] or (
                node.startswith('/reserved') and get('-tx', node, 'no-map')):
            raise ValueError(f'Unexpected memory region: {node}')


def write_module(root, name, data):
    if any(part in ('', '.', '..') for part in name.split('/')):
        raise ValueError('Invalid module path')
    if name.endswith('.ko') and (data[:6] != b'\x7fELF\x01\x01' or data[18:20] != b'\x28\x00'
                                 or b'vermagic=' + root.name.encode() + b' ' not in data):
        raise ValueError(f'Wrong architecture or kernel release: {name}')
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as f:
        f.write(data)


def unpack_modules(path, root):
    if component.package_version(path, PACKAGE) != root.name:
        raise ValueError('Module package version mismatch')
    blob = component.deb_member(path, b'data.tar.xz', 64 << 20)
    prefix = f'./usr/lib/modules/{root.name}/'
    marker = False
    remaining = 128 << 20
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:xz') as archive:
        for entry in archive:
            if entry.isdir():
                continue
            remaining -= entry.size
            if (not entry.isfile() or entry.uid or entry.gid or entry.size < 0
                    or remaining < 0 or entry.mode & 0o6022):
                raise ValueError('Unexpected module archive entry')
            data = archive.extractfile(entry).read()
            if entry.name == './usr/share/smokemainline/kernel-release' and not marker:
                marker = data == (root.name + '\n').encode()
                if not marker:
                    raise ValueError('Wrong kernel release marker')
            elif entry.name.startswith(prefix):
                write_module(root, entry.name[len(prefix):], data)
            else:
                raise ValueError(f'Unexpected package file: {entry.name}')
    if not marker:
        raise ValueError('Missing kernel release marker')


def release(source, work, modules):
    doc = component.verify_catalog((source / 'latest.json').read_bytes(), 'kernel')
    version = doc['version']
    identifier(version)
    if doc['peer'] != '*' or type(doc['sequence']) is not int:
        raise ValueError('Expected an independent kernel release')
    path = source / 'kernel.zip'
    if path.stat().st_size != doc['size']:
        raise ValueError('Wrong kernel.zip size')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != doc['sha256']:
        raise ValueError('Wrong kernel.zip digest')
    deb = work / (PACKAGE + '.deb')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sorted(archive.namelist()) != ['boot.img', deb.name] or any(
                item.compress_type != zipfile.ZIP_STORED or stat.S_ISLNK(item.external_attr >> 16)
                or item.file_size > len(raw) for item in archive.infolist()):
            raise ValueError('Unexpected kernel.zip layout')
        image = archive.read('boot.img')
        deb.write_bytes(archive.read(deb.name))
    unpack_modules(deb, modules / version)
    return (doc['tag'], version, doc['sequence'], component.kernel_sections(image),
            bytes.fromhex(doc['sha256']), bytes.fromhex(component.digest(deb)))


def development(source, modules):
    raw = (source / 'build-info.json').read_bytes()
    info = json.loads(raw)
    version = info['kernel_release']
    identifier(version)
    if (info['dirty'] or info['kernel_override'] or not info['boot_debian'] or info['public']
            or info['boot_image']['cmdline'] != bootimg.DEBIAN_ARGS
            or not re.fullmatch('[a-f0-9]{40}', info['source_tree'])
            or not version.endswith('-smoke-' + info['source_tree'][:12])):
        raise ValueError('Expected a clean Debian development build')
    image = (source / 'boot-test.img').read_bytes()
    hashes = info['sha256']
    if sha256(image).hexdigest() != hashes['boot-test.img']:
        raise ValueError('Development image mismatch')
    parts = component.kernel_sections(image, bootimg.DEBIAN_ARGS)
    for part, key in zip(parts, ('zImage', 'initramfs.cpio.gz', 'tegra124-xiaomi-mocha.dtb')):
        if sha256(part).hexdigest() != hashes[key]:
            raise ValueError(f'Development section mismatch: {key}')
    prefix = f'lib/modules/{version}/'
    index = sha256()
    for name in sorted(k for k in hashes if k.startswith(prefix)):
        path = source / name
        if not path.resolve().is_relative_to((source / prefix).resolve()) or path.is_symlink():
            raise ValueError('Invalid development module path')
        data = path.read_bytes()
        if sha256(data).hexdigest() != hashes[name]:
            raise ValueError(f'Development module mismatch: {name}')
        write_module(modules / version, name[len(prefix):], data)
        index.update(f'{hashes[name]}  {name}\n'.encode())
    # Local builds carry a build record and a module inventory instead of ZIP and deb.
    return 'dev-' + info['source_tree'][:12], version, 1, parts, sha256(raw).digest(), index.digest()


def sign(body, key, work):
    message = work / 'body'
    message.write_bytes(body)
    sig = subprocess.check_output(['openssl', 'pkeyutl', '-sign', '-rawin', '-inkey', key,
                                   '-passin', 'pass:', '-in', message])
    if len(sig) != 64:
        raise ValueError('Expected an Ed25519 signature')
    return body + sig


def stage(output, key, generation, working, trial=None, dev=False):
    if not 0 < generation < 1 << 64 or output.exists() or output.is_symlink():
        raise ValueError('Expected a fresh output directory and nonzero u64 generation')
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise ValueError('Expected an owner-only k0 signing key')
    public = subprocess.check_output(['openssl', 'pkey', '-in', key, '-passin', 'pass:',
                                      '-pubout', '-outform', 'DER'])
    if len(public) != 44 or not public.startswith(bytes.fromhex('302a300506032b6570032100')):
        raise ValueError('Use an Ed25519 k0 key')
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        result = work / 'stage'
        app = result / 'APP/kernels'
        modules = result / 'UDA/usr/lib/modules'
        app.mkdir(parents=True)
        (result / 'k0-public.raw').write_bytes(public[12:])
        proofs = result / "manager"
        proofs.mkdir()
        slots = []
        previous = 0
        args = bootimg.DEBIAN_ARGS if dev else bootimg.PUBLIC_ARGS
        for source in (working, trial):
            if source is None:
                slots.append(bytes(192))
                continue
            kit_data = development(source, modules) if dev else release(source, work, modules)
            name, version, seq, parts, origin, package = kit_data
            folder = app / name
            directory = '/kernels/' + name
            if len(directory) >= 64 or (not dev and seq <= previous):
                raise ValueError('Expected a short path and an increasing release sequence')
            previous = seq
            folder.mkdir()
            root = modules / version
            files = {f.relative_to(root).as_posix() for f in root.rglob('*.ko')}
            if not files or files != {line.split(':')[0] for line in (root / 'modules.dep').read_text().splitlines()}:
                raise ValueError('Incomplete kernel module set')
            if len(parts[2]) > 2 << 20 or len(args) >= 128:
                raise ValueError('Unsupported k0 section size')
            body = struct.pack('<8sI8x64s64s128s32s32s', b'K0KIT\0\1\0', seq, PROFILE,
                               identifier(version), args.encode(), origin, package)
            for filename, data in zip(SECTIONS, parts):
                (folder / filename).write_bytes(data)
                body += struct.pack('<I32s', len(data), sha256(data).digest())
            check_tree(folder / 'board.dtb', dev)
            kit = sign(body, key, work)
            (folder / 'kit.bin').write_bytes(kit)
            inventory = sha256()
            for item in sorted(f for f in root.rglob('*') if f.is_file()):
                relative = item.relative_to(root).as_posix()
                if not relative.isascii() or any(ord(c) < 32 for c in relative):
                    raise ValueError('Invalid module inventory path')
                digest = sha256(item.read_bytes()).hexdigest()
                inventory.update(f'{digest}  lib/modules/{version}/{relative}\n'.encode())
            proof = b'K0MOD\1\0\0' + sha256(kit).digest() + inventory.digest()
            (proofs / version).write_bytes(sign(proof, key, work))
            slots.append(struct.pack('<64s64s32s32s', directory.encode(), identifier(version),
                                     origin, sha256(kit).digest()))
        header = struct.pack('<8sQBB6x64s40s', b'K0PLAN\1\0', generation, 2 if trial else 0,
                             int(trial is not None), PROFILE, b'APP')
        signed_plan = sign(header + b''.join(slots), key, work)
        (app / 'plan.bin').write_bytes(signed_plan)
        if not trial:
            # Keep the authorization with its kit when another plan takes
            # over. Never turn an unconfirmed trial into a standalone choice.
            (folder / 'select.bin').write_bytes(signed_plan)
            if not dev and generation == seq:
                # Only an independently signed working release can authorize
                # a permanent choice. Never derive one from a trial pair.
                (result / 'k0-working.bin').write_bytes(
                    signed_plan + kit + (proofs / version).read_bytes())
        if trial:
            # This checkpoint keeps the current kernel bootable while replacing
            # both state sectors. It never grants a trial attempt.
            checkpoint = header[:16] + bytes(8) + header[24:] + slots[0] + bytes(192)
            signed = sign(checkpoint, key, work)
            (proofs / 'working.bin').write_bytes(signed)
            if not dev:
                name = 'k0-' + slots[0][160:].hex() + '.bin'
                (result / name).write_bytes(signed + (app / 'plan.bin').read_bytes() +
                                            kit + (proofs / version).read_bytes())
        result.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--key', required=True, type=Path)
    parser.add_argument('--generation', required=True, type=int)
    parser.add_argument('--working', required=True, type=Path)
    parser.add_argument('--trial', type=Path)
    parser.add_argument('--dev', action='store_true', help='use local Debian builds instead of signed releases')
    stage(**vars(parser.parse_args()))
