#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Deploy a clean development build or select a saved APP kit over SSH."""
import argparse
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess as sp
import sys
import tarfile
import tempfile
import time

import k0

HELPER = '/usr/libexec/mipad-update'
APP = '/dev/disk/by-partlabel/APP'
LNX = '/dev/disk/by-partlabel/LNX'
DTB = 'tegra124-xiaomi-mocha.dtb'
LOCK = f'''exec 9<>/var/lib/mipad-manager/lock
flock -n 9
test -z "$(findmnt -rn -S "$(readlink -f {APP})")"
'''
DEV_STATUS = r"grep -Eq '^development [^ ]+ [0-9a-f]{64} [0-9a-f]{64}( updated)?$' /run/smoke/k0-status"
# The boot scan has a 90-second systemd timeout. Allow for SSH and polling.
SCAN_TIMEOUT = 105


def require(ok, message):
    if not ok:
        raise ValueError(message)


def build_dir(location, work):
    """Retrieve only the artifacts described by the remote build record."""
    if ':' not in location:
        return Path(location)
    host, path = location.split(':', 1)
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', host) and path.startswith('/'),
            'Expected an SSH alias and an absolute build directory')
    cmd = ['ssh', '-oBatchMode=yes', host]
    cd = 'cd ' + shlex.quote(path) + ' && '
    raw = sp.check_output(cmd + [cd + 'cat build-info.json'], timeout=30)
    info = json.loads(raw)
    names = ['boot-test.img', DTB] + [
        n for n in info['sha256'] if n.startswith('lib/modules/' + info['kernel_release'] + '/')]
    require(len(names) > 2 and all(re.fullmatch(r'[A-Za-z0-9_+./-]+', n)
                                   and '..' not in n.split('/') for n in names), 'Invalid build paths')
    archive = sp.check_output(cmd + [cd + shlex.join(['tar', '-czf', '-', *names])], timeout=120)
    work.mkdir()
    (work / 'build-info.json').write_bytes(raw)
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
        for name in names:
            entry = tar.getmember(name)
            require(entry.isfile(), 'Expected a regular build artifact')
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tar.extractfile(entry).read())
    return work


def prepare(source, destination, generation, public):
    info = json.loads((source / 'build-info.json').read_bytes())
    require(sha256((source / DTB).read_bytes()).hexdigest() == info['sha256'][DTB],
            'Standalone DTB differs from the build record')
    k0.stage(destination, Path(os.environ['K0_DEV_KEY']), generation, source, dev=True)
    require((destination / 'k0-public.raw').read_bytes() == public, 'Wrong dev signing key')
    folder = 'dev-' + info['source_tree'][:12]
    plan = (destination / 'APP/kernels/plan.bin').read_bytes()
    print('Build', info['patches_commit'], info['kernel_release'], flush=True)
    return folder, info['kernel_release'], plan[288:320].hex(), plan


def archive(stage):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w:gz', compresslevel=2) as tar:
        for name in ('APP', 'UDA'):
            tar.add(stage / name, arcname=name)
    return data.getvalue()


def check_report(report, plan):
    kit = plan[288:320]
    expected = struct.pack('>8s8s32s32sBBBBI32s8x48s', b'K0BR\2\1\1\0', plan[8:16][::-1],
                           kit, sha256(plan).digest(), 0, 0, 1, 1, 0, kit, b'\1\3APP')
    require(len(plan) == 576 and plan[:8] == b'K0PLAN\1\0' and not any(plan[16:24])
            and report == expected, 'Unexpected boot, fallback or stale k0 plan')


def parse_inventory(data):
    lines = data.decode().splitlines()
    require(len(lines) >= 2, 'Missing kernel inventory')
    digest, invalid = lines[0].split()
    rows = [line.split() for line in lines[1:]]
    require(invalid == '0' and re.fullmatch('[0-9a-f]{64}', digest) and
            all(len(r) == 9 and re.fullmatch('[0-9a-f]{64}', r[2]) and
                set(r[3:]) <= {'0', '1'} and r[3] == r[4] for r in rows) and
            all(len({r[i] for r in rows}) == len(rows) for i in range(3)) and
            sum(r[3] == '1' for r in rows) == 1, 'Invalid kernel inventory')
    return digest, {r[0]: r for r in rows}


def check_kits(before, after, saved, release, target):
    # A truncated list may still contain the running kit in its first row.
    expected = {name: row[1:3] for name, row in before.items()}
    expected[saved] = [release, target]
    require({name: row[1:3] for name, row in after.items()} == expected and
            after[saved][3:5] == ['1', '1'], 'Selected kit or modules did not verify')


class Tablet:
    def __init__(self):
        serial = os.environ['K0_SERIAL']
        require(re.fullmatch('[A-Za-z0-9]+', serial), 'Invalid device serial')
        self.ssh = shlex.split(os.environ.get('K0_SSH', 'ssh -oBatchMode=yes smoke-dev'))
        self.guard = f'''set -eu
test "$(cat /sys/kernel/config/usb_gadget/smoke/strings/0x409/serialnumber)" = {serial}
test "$(cat /etc/smokemainline/k0/profile)" = dev
test -f /etc/smokemainline/k0/working-only
test ! -e /proc/device-tree/chosen/k0,probe
test ! -e /run/smoke/k0-trial
test ! -L /system-update
test ! -e /system-update
test ! -e /var/lib/mipad-manager/pending
test "$(blockdev --getro {LNX})" = 1
'''

    def run(self, cmd, data=b'', timeout=60):
        proc = sp.run(self.ssh + [self.guard + cmd], input=data, capture_output=True, timeout=timeout)
        if proc.returncode:
            raise RuntimeError(proc.stderr.decode(errors='replace').strip() or
                               f'Tablet precondition or SSH failed ({proc.returncode})')
        return proc.stdout

    def plan(self, filename='plan.bin'):
        return self.run(LOCK + f'debugfs -R "cat /kernels/{filename}" {APP} 2>/dev/null')

    def publish(self, command, data, old, target):
        try:
            self.run(command, data, timeout=180)
        except (RuntimeError, sp.TimeoutExpired) as exc:
            # A disconnect can also happen after the atomic rename.
            try:
                live = self.plan()
            except (RuntimeError, sp.TimeoutExpired):
                live = None
            if live == old:
                status = 'Original plan still selected'
            elif live == target:
                status = 'New plan already selected. Verify APP before reboot'
            else:
                status = 'Unknown plan. Inspect APP before retrying'
            raise RuntimeError(f'{exc}. {status}. No reboot requested.') from exc

    def inventory(self, check=LOCK):
        return parse_inventory(self.run(f'''{HELPER} k0-status
{check}
{DEV_STATUS}
cat /run/smoke/k0-kernels''', timeout=SCAN_TIMEOUT))

    def boot_inventory(self, current, plan):
        # The oneshot already verifies every kit and module under the updater
        # lock. Wait outside that lock, then check the live plan and snapshot.
        # A removal can change APP without changing the selected plan. Count
        # sectors written/discarded, since debugfs can issue a zero-byte flush.
        # The helper creates the tmpfs mountpoint before checking modules.
        unit = 'ActiveState,Result,ConditionResult,ExecMainStatus,ExecMainExitTimestampMonotonic'
        check = LOCK + self.guard + f'''
test "$(cat /proc/sys/kernel/random/boot_id)" = {shlex.quote(current)}
test ! -e /var/lib/mipad-manager/k0-reboot
test ! -e /var/lib/mipad-manager/k0-modules/transition.pending
test "$(debugfs -R "cat /kernels/plan.bin" {APP} 2>/dev/null | sha256sum | cut -d' ' -f1)" = {sha256(plan).hexdigest()}
'''
        data = self.run(f'''while [ "$(systemctl is-active mipad-k0.service)" = activating ]; do sleep 1; done
{check}
cd /run/smoke
app=$(basename "$(readlink -f {APP})")
if unit=$(systemctl show mipad-k0.service -p {unit}) &&
   echo "$unit" | grep -qx 'ActiveState=inactive' &&
   echo "$unit" | grep -qx 'Result=success' &&
   echo "$unit" | grep -qx 'ConditionResult=yes' &&
   echo "$unit" | grep -qx 'ExecMainStatus=0' &&
   echo "$unit" | grep -Eq '^ExecMainExitTimestampMonotonic=[1-9][0-9]*$' &&
   test "$(findmnt -rn -o FSTYPE -T .)" = tmpfs &&
   test -s k0-kernels && test k0-status -nt k0-kernels && {DEV_STATUS} &&
   awk 'NF >= 15 && $7 == 0 && $9 == 0 && $14 == 0 {{ ok=1 }} END {{ exit !ok }}' "/sys/class/block/$app/stat" &&
   awk '$5 ~ "^/usr($|/lib($|/modules(/|$)))" {{ exit 1 }}' /proc/self/mountinfo &&
   changed=$(find /usr/lib/modules -cnewer k0-app -print -quit) && test -z "$changed"; then
    cat k0-kernels
fi''', timeout=SCAN_TIMEOUT)
        if data:
            return parse_inventory(data)
        # The helper takes the same lock. Only invoke it after SSH releases it.
        print('Boot inventory unavailable or changed, rescanning kits', flush=True)
        return self.inventory(check)

    def state(self):
        return self.run(f'''cat /proc/sys/kernel/random/boot_id
uname -r
sha256sum {LNX} | cut -d' ' -f1''').decode().split()

    def report(self):
        return self.run('cat /proc/device-tree/chosen/k0,boot-result')

    def deploy(self, build, saved):
        before, running, lnx = self.state()
        active, rows = self.inventory()
        old = self.plan()
        require(sha256(old).hexdigest() == active, 'Plan changed during inspection')
        check_report(self.report(), old)
        guard = f'''test "$(cat /proc/sys/kernel/random/boot_id)" = {shlex.quote(before)}
test -z "$(cat /sys/class/rtc/rtc*/wakealarm)"
'''
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / 'kit'
            if build:
                public = self.run('cat /etc/smokemainline/k0/k0-public.raw')
                source = build_dir(build, Path(tmp) / 'build')
                saved, release, target, plan = prepare(source, stage,
                    int.from_bytes(old[8:16], 'little') + 1, public)
                if saved in rows:
                    require(rows[saved][1:3] == [release, target], 'Different kit already stored')
            if saved in rows:
                _, release, target, _, _, _, _, selectable, _ = rows[saved]
                require(re.fullmatch('dev-[0-9a-f]{12}', saved) and selectable == '1',
                        'Saved kit is already running or unavailable')
                plan = self.plan(saved + '/select.bin')
                require(len(plan) == 576 and plan[288:320].hex() == target, 'Missing signed selection')
                print('Reusing', saved, flush=True)
                self.publish(guard + f'{HELPER} select-kernel {active} {target}', b'', old, plan)
            else:
                require(build and release != running, 'Unknown or conflicting build')
                # No block device is opened for writing until the full stream
                # is in private tmpfs and the signed kit has been checked.
                self.publish(guard + f'''work=$(mktemp -d /run/k0-dev.XXXXXXXX)
trap 'cd /; rm -rf -- "$work"' EXIT
cd "$work"
tar -xzf -
{HELPER} install-dev {active}''', archive(stage), old, plan)
        require(self.plan() == plan and self.plan('previous.bin') == old,
                'Plan publication uncertain. Inspect APP before rebooting.')
        require(self.state() == [before, running, lnx], 'Device changed before reboot')
        print('Selected', release, 'generation', int.from_bytes(plan[8:16], 'little'), flush=True)
        started = time.monotonic()
        self.run(LOCK + guard + f'''test "$(debugfs -R "cat /kernels/plan.bin" {APP} 2>/dev/null | sha256sum | cut -d' ' -f1)" = {sha256(plan).hexdigest()}
e2fsck -fn {APP} >/dev/null
systemctl --no-block reboot''')
        while time.monotonic() - started < 180:
            time.sleep(2)
            try:
                current = self.run('cat /proc/sys/kernel/random/boot_id', timeout=7).decode().strip()
            except (RuntimeError, sp.TimeoutExpired):
                continue
            if current and current != before:
                break
        else:
            raise RuntimeError('No verified reboot. Inspect UART and the selected plan before retrying.')
        check_report(self.report(), plan)
        digest, verified = self.boot_inventory(current, plan)
        require(self.state() == [current, release, lnx], 'Wrong kernel or changed LNX')
        require(digest == sha256(plan).hexdigest(), 'Unexpected inventory plan')
        check_kits(rows, verified, saved, release, target)
        print('Verified', release, current, 'LNX unchanged', lnx, f'{time.monotonic()-started:.1f}s')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('build', nargs='?', help='Build directory or SSH_ALIAS:/absolute/path')
    source.add_argument('--select', metavar='dev-HASH', help='Select a saved working kit')
    args = parser.parse_args()
    try:
        Tablet().deploy(args.build, args.select)
    except (OSError, KeyError, ValueError, RuntimeError, tarfile.TarError, sp.SubprocessError) as exc:
        sys.exit(f'k0 deployment stopped: {exc}')
