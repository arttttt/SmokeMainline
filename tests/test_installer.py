# SPDX-License-Identifier: GPL-2.0-only
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer import pack


class InstallerTest(unittest.TestCase):
    def test_firmware_is_required(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pack, 'HERE', Path(tmp)):
            firmware = Path(tmp) / 'firmware'
            firmware.mkdir()
            with self.assertRaises(FileNotFoundError):
                pack.firmware()
            (firmware / pack.TOS).write_bytes(b'damaged')
            with self.assertRaises(ValueError):
                pack.firmware()

    def test_full_zip_and_bootloader_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / 'boot.img').write_bytes(b'ANDROID!' + bytes(4096))
            data = bytearray(pack.MIB)
            struct.pack_into('<I', data, 1024 + 4, len(data) // 4096)
            struct.pack_into('<I', data, 1024 + 24, 2)
            data[1080:1082] = b'\x53\xef'
            data[1144:1155] = b'SmokeDebian'
            raw = stage / 'debian.ext4'
            raw.write_bytes(data)
            pack.package(stage, raw, stage / 'install.zip')
            with zipfile.ZipFile(stage / 'install.zip') as archive:
                script = archive.read(pack.META + 'update-binary').decode()
                for name, expected in pack.FIRMWARE.items():
                    blob = archive.read('install/firmware-update/' + name)
                    self.assertEqual(hashlib.sha256(blob).hexdigest(), expected)
                self.assertEqual(archive.read('install/debian.ext4.0'), data)
                self.assertEqual(archive.read('install/boot.img'), (stage / 'boot.img').read_bytes())

        # Only run the comparison loop. Simulate a different partition by
        # changing one digest, including cases where only a backup is stale.
        loop = script[script.index('stage=0'):script.index('actual=$(rootfs')]
        subprocess.run(['sh', '-n'], text=True, input=script, check=True)
        usp = script[script.index('usp=$('):script.index('# Same decisions as Android')]
        blob = pack.firmware()[pack.BLOB]
        for content, busy in ((bytes(8192), 0), (blob, 0), (blob[:5000] + bytes(5000), 0), (b'other' * 1000, 1)):
            with self.subTest(usp=content[:8]), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / 'USP').write_bytes(blob)
                (Path(tmp) / 'media').write_bytes(content)
                result = subprocess.run(['sh', '-s', tmp], text=True, input='''set -eu
tmp=$1
sha256_stream() { shasum -a 256 | cut -d ' ' -f 1; }
prefix() { head -c "$2" "$tmp/media" | sha256_stream; }
fail() { exit 1; }
''' + usp)
                self.assertEqual(result.returncode, busy)
        for part in ('none', 'EBT', 'RBL', 'NVC', 'RMB', 'WB0', 'DFI'):
            with self.subTest(part=part):
                result = subprocess.check_output(
                    ['sh', '-s', part], text=True,
                    input='''set -eu
changed=$1
part() { :; }
prefix() {
    if [ "$1" = "$changed" ]; then echo stale; else echo "$expected"; fi
}
''' + loop + 'echo "$stage"\n')
                self.assertEqual(result.strip(), '0' if part == 'none' else '1')
