#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a disposable 64 MiB APP model from a staged two-kernel plan."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

import k0

TAIL = 1 << 20
SIZE = 64 << 20


def record(plan, phase):
    """Canonical K0TRY v2 sector, bound to the entire plan and its trial slot."""
    if (len(plan) != 576 or plan[:8] != b'K0PLAN\x01\0' or not any(plan[8:16])
            or plan[16:24] != b'\2\1' + bytes(6) or plan[24:88] != k0.PROFILE
            or plan[88:128] != b'APP' + bytes(37) or phase not in (0, 1, 2)):
        raise ValueError('Expected a one-attempt plan for APP')
    raw = struct.pack('<8s8sBBB5x32s64sQ', b'K0TRY\2\0\0', plan[8:16], 1, phase > 0,
                      phase == 2, sha256(plan).digest(), plan[448:512], phase).ljust(508, b'\0')
    return raw + struct.pack('<I', zlib.crc32(raw))


def check_layout(sb):
    # This builder requests a clean ext4 with 4 KiB blocks and no journal.
    count = struct.unpack_from('<I', sb, 4)[0]
    compat, incompat, ro = struct.unpack_from('<III', sb, 92)
    if (sb[56:60] != b'\x53\xef\1\0' or sb[24:28] != b'\2\0\0\0' or
            sb[336:340] != bytes(4) or count != (SIZE - TAIL) // 4096 or
            compat & 4 or incompat & 0x42 != 0x42 or incompat & ~0x22c2 or ro & 0x200):
        raise ValueError('Unsupported filesystem or missing APP tail')


def make_image(app, public, output):
    if output.exists() or output.is_symlink():
        raise ValueError('Use a new model image')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        image = work / 'image'
        subprocess.run(['mke2fs', '-q', '-t', 'ext4', '-b', '4096', '-O', '^has_journal',
                        '-d', app, image, str((SIZE - TAIL) // 4096)], check=True)
        subprocess.run(['e2fsck', '-fn', image], check=True, stdout=subprocess.DEVNULL)
        plan = subprocess.check_output(['debugfs', '-R', 'cat /kernels/plan.bin', image],
                                       stderr=subprocess.PIPE)
        first = record(plan, 0)
        if plan != (app / 'kernels/plan.bin').read_bytes() or len(public) != 32:
            raise ValueError('APP plan or verification key mismatch')
        (work / 'key').write_bytes(bytes.fromhex('302a300506032b6570032100') + public)
        (work / 'body').write_bytes(plan[:512])
        (work / 'sig').write_bytes(plan[512:])
        subprocess.run(['openssl', 'pkeyutl', '-verify', '-rawin', '-pubin', '-keyform', 'DER',
                        '-inkey', work / 'key', '-in', work / 'body', '-sigfile', work / 'sig'],
                       check=True, stdout=subprocess.DEVNULL)
        with image.open('r+b') as out:
            out.seek(1024)
            check_layout(out.read(512))
            if out.seek(0, os.SEEK_END) != SIZE - TAIL:
                raise ValueError('Unexpected filesystem image size')
            out.truncate(SIZE)
            for offset in (SIZE - TAIL, SIZE - TAIL // 2):
                out.seek(offset)
                out.write(first)
            out.flush()
            os.fsync(out.fileno())
        with image.open('rb') as src:
            src.seek(SIZE - TAIL)
            if src.read() != first.ljust(TAIL // 2, b'\0') * 2:
                raise OSError('APP trial state readback failed')
        # Never truncate or reinitialize an existing image, even on a retry.
        os.link(image, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('public_key', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    make_image(args.app, args.public_key.read_bytes(), args.output)
