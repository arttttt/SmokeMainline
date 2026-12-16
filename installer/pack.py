#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package a checked SmokeMainline release for OrangeFox on mocha."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
TOS = 'tos-psci-0.2.img'
BLOB = 'bootloader-miui-V9.2.4.0.blob'
FIRMWARE = {
    TOS: '00161e2102504bdac77c8bf364fc1b1de32afe3d367b0e93495cb20de2593300',
    BLOB: 'e07800ba8b601a77b97aef45147e7398a054d56424b2d91ae7c9f487d88c14af',
}
BOOT_PARTS = {'EBT', 'RBL', 'NVC', 'RMB', 'WB0', 'DFI'}
MIB = 1024 * 1024
META = 'META-INF/com/google/android/'
OUTPUT = 'SmokeMainline-mocha.zip'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def boot_images(blob):
    # Both the entry table and its data start relative to the signed payload.
    # RBL and RMB share data with their primary copies. Check all six targets.
    magic, size, signature = struct.unpack_from('<20sII', blob)
    if magic != b'-SIGNED-BY-SIGNBLOB-' or 28 + size + signature != len(blob):
        raise ValueError('Unexpected signed blob')
    payload = memoryview(blob)[28:28 + size]
    tag, _, _, offset, count = struct.unpack_from('<16sIIII', payload)
    if tag != b'MSM-RADIO-UPDATE' or count != len(BOOT_PARTS):
        raise ValueError('Unexpected update header')
    images = {}
    for i in range(count):
        raw, start, length, _ = struct.unpack_from('<4sIII', payload, offset + 16 * i)
        part = raw.rstrip(b'\0').decode('ascii')
        if (part not in BOOT_PARTS or part in images or not length
                or start < offset + count * 16 or start + length > size):
            raise ValueError('Unexpected bootloader entry')
        images[part] = payload[start:start + length]
    return images


def firmware():
    files = {}
    for name, expected in FIRMWARE.items():
        data = (HERE / 'firmware' / name).read_bytes()
        if digest(data) != expected:
            raise ValueError(f'Bad firmware SHA-256 for {name}')
        files[name] = data
    return files


def package(stage, raw, output):
    files = firmware()
    checks = boot_images(files[BLOB])
    boot = (stage / 'boot.img').read_bytes()
    if not boot.startswith(b'ANDROID!') or not 2048 < len(boot) <= 20 * MIB:
        raise ValueError('Invalid mocha boot image')
    size = raw.stat().st_size
    if not size or size % MIB:
        raise ValueError('Expected a whole number of MiB in the ext4 image')
    with raw.open('rb') as image, zipfile.ZipFile(
            output, 'x', zipfile.ZIP_DEFLATED, allowZip64=False, compresslevel=3) as archive:
        image.seek(1024)
        sb = image.read(136)
        if (sb[56:58] != b'\x53\xef' or sb[120:136].rstrip(b'\0') != b'SmokeDebian'
                or struct.unpack_from('<I', sb, 24)[0] != 2
                or struct.unpack_from('<I', sb, 4)[0] * 4096 != size):
            raise ValueError('Expected the checked SmokeDebian ext4 filesystem')
        image.seek(0)
        # Keep each entry below ZIP32 limits. OrangeFox can stream these in
        # order even when recovery has less RAM than the compressed image.
        root = hashlib.sha256()
        number = 0
        while chunk := image.read(64 * MIB):
            root.update(chunk)
            archive.writestr(f'install/debian.ext4.{number}', chunk)
            number += 1
        archive.writestr('install/boot.img', boot)
        for name, data in files.items():
            archive.writestr('install/firmware-update/' + name, data)

        # Recovery uses an English-only console. Keep localized catalogs in Debian.
        script = (HERE / 'update-binary').read_text(encoding='ascii')
        fields = {
            'CHUNKS': number, 'ROOT_MIB': size // MIB, 'ROOT_SHA': root.hexdigest(),
            'BOOT_SIZE': len(boot), 'BOOT_SHA': digest(boot),
            'TOS_SIZE': len(files[TOS]), 'TOS_SHA': digest(files[TOS]),
            'BLOB_SIZE': len(files[BLOB]), 'BLOB_SHA': digest(files[BLOB]),
            'ENTRIES': '\n'.join(f'{name} {len(data)} {digest(data)}'
                                for name, data in checks.items()),
        }
        for key, value in fields.items():
            token = f'@{key}@'
            if script.count(token) != 1:
                raise ValueError(f'Expected one {token} in update-binary')
            script = script.replace(token, str(value))
        binary = zipfile.ZipInfo(META + 'update-binary')
        binary.external_attr = 0o100755 << 16
        archive.writestr(binary, script)
        archive.writestr(META + 'updater-script', '# OrangeFox runs update-binary\n')


def main(stage):
    # Keep temporary data beside the build, on the same filesystem.
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        raw = Path(tmp) / 'debian.ext4'
        subprocess.run(['simg2img', stage / 'debian-armhf.img', raw], check=True)
        output = Path(tmp) / OUTPUT
        package(stage, raw, output)
        output.replace(stage / OUTPUT)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
