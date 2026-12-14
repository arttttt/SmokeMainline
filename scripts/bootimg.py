# SPDX-License-Identifier: GPL-2.0-only
"""Package a temporary Mocha boot image with a separate legacy DT section."""

import gzip
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys

PAGE = 2048
MAX_SIZE = 20 * 1024 * 1024
CMDLINE = "rdinit=/init fbcon=font:TER16x32 consoleblank=0 panic=10"
WATCHDOG_ARGS = ("watchdog.handle_boot_enabled=0 mocha_boot_watchdog=60 "
                 "ignore_loglevel initcall_debug")


def cmdline(boot_watchdog):
    return f"{CMDLINE} {WATCHDOG_ARGS}" if boot_watchdog else CMDLINE


# gen_init_cpio creates these device nodes in the archive without root.
MANIFEST = b"""dir /dev 0755 0 0
nod /dev/console 0600 0 0 c 5 1
nod /dev/kmsg 0600 0 0 c 1 11
dir /proc 0555 0 0
dir /sys 0555 0 0
dir /bin 0755 0 0
file /bin/busybox busybox 0755 0 0
file /bin/bootloader bootloader 0755 0 0
file /bin/control control 0644 0 0
file /init init 0755 0 0
"""


def check_busybox(data):
    if (len(data) < 52 or data[:6] != b"\x7fELF\x01\x01" or
            struct.unpack_from("<HH", data, 16) != (2, 40)):
        raise ValueError("BUSYBOX must be a static 32-bit ARM ELF executable")
    offset, = struct.unpack_from("<I", data, 28)
    stride, count = struct.unpack_from("<HH", data, 42)
    if stride != 32 or not count or offset + count * stride > len(data):
        raise ValueError("Invalid BusyBox program headers")
    types = {struct.unpack_from("<I", data, offset + i * stride)[0] for i in range(count)}
    if 1 not in types or 3 in types:  # PT_LOAD, PT_INTERP
        raise ValueError("BusyBox must run without a dynamic loader")


def inputs():
    tools = {}
    for key in ("MKBOOTIMG", "BUSYBOX"):
        path = Path(os.environ.get(key, ""))
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"Set {key} to an absolute file path for --boot-img")
        tools[key] = path.read_bytes()
    check_busybox(tools["BUSYBOX"])
    if b"'--dt'" not in tools["MKBOOTIMG"] and b'"--dt"' not in tools["MKBOOTIMG"]:
        raise ValueError("MKBOOTIMG must be the Mocha Python tool with --dt support")
    return tools


def validate_payloads(kernel, dt):
    if len(kernel) < 48:
        raise ValueError("Missing or truncated ARM zImage")
    magic, start, end = struct.unpack_from("<III", kernel, 36)
    if magic != 0x016f2818 or end - start != len(kernel):
        raise ValueError("Expected a standalone ARM zImage without an appended DTB")
    if (len(dt) < 40 or struct.unpack_from(">II", dt) != (0xd00dfeed, len(dt))
            or b"xiaomi,mocha\0" not in dt):
        raise ValueError("Expected one Mocha device tree")


def verify(image, kernel, ramdisk, dt, expected_cmdline=CMDLINE):
    if not PAGE <= len(image) <= MAX_SIZE or image[:8] != b"ANDROID!":
        raise ValueError("Invalid Mocha boot image size or magic")
    k, ka, r, ra, second, _, tags, page, dt_size = struct.unpack_from("<9I", image, 8)
    if (ka, ra, tags, page) != (0x10008000, 0x12000000, 0x10000100, PAGE):
        raise ValueError("Unexpected boot layout")
    if not all((k, r, dt_size)) or (k, r, second, dt_size) != (len(kernel), len(ramdisk), 0, len(dt)):
        raise ValueError("Bad section sizes, check legacy --dt support")
    if image[64:576].split(b"\0", 1)[0] != expected_cmdline.encode():
        raise ValueError("Unexpected boot command line")

    # The v0 image ID includes a length word for the empty second stage.
    digest = hashlib.sha1()
    offset = PAGE
    for part in (kernel, ramdisk, b"", dt):
        if image[offset:offset + len(part)] != part:
            raise ValueError("Boot image payload differs from the build")
        digest.update(part)
        digest.update(struct.pack("<I", len(part)))
        offset += (len(part) + PAGE - 1) // PAGE * PAGE
    if offset != len(image) or image[576:596] != digest.digest():
        raise ValueError("Unexpected boot image length or ID")


def build_bootloader_helper(cc, obj, recipe, work):
    # Use the same compiler and generated ARM syscall numbers as the kernel.
    src = obj.parent / "src"
    target = ["--target=arm-linux-gnueabihf", "-fuse-ld=lld"] if os.environ.get("LLVM") else []
    subprocess.run([cc, *target, "-marm", "-march=armv7-a", "-mfpu=vfpv3-d16",
                    "-nostdlib", "-static", "-Wl,--build-id=none", "-nostdinc",
                    "-I", src / "arch/arm/include/uapi", "-I", src / "include/uapi",
                    "-I", obj / "arch/arm/include/generated/uapi",
                    recipe / "scripts/bootloader.S", "-o", work / "bootloader"],
                   check=True, stdout=sys.stderr)


def package(dest, dtb, obj, recipe, tools, temp, command_line, cc):
    kernel = (dest / "zImage").read_bytes()
    dt = (dest / dtb).read_bytes()
    validate_payloads(kernel, dt)

    work = temp / "boot"
    work.mkdir()
    build_bootloader_helper(cc, obj, recipe, work)
    (work / "control").write_bytes((recipe / "scripts/control").read_bytes())
    (work / "busybox").write_bytes(tools["BUSYBOX"])
    (work / "mkbootimg").write_bytes(tools["MKBOOTIMG"])
    (work / "init").write_bytes((recipe / "scripts/init").read_bytes())
    subprocess.run([obj / "usr/gen_init_cpio", "-t", "0", "-o", "init.cpio", "-"],
                   cwd=work, input=MANIFEST, check=True, stdout=sys.stderr)
    ramdisk = gzip.compress((work / "init.cpio").read_bytes(), mtime=0)
    (dest / "initramfs.cpio.gz").write_bytes(ramdisk)
    cmd = [sys.executable, work / "mkbootimg", "--header_version", "0",
           "--base", "0x10000000", "--pagesize", str(PAGE), "--kernel_offset", "0x8000",
           "--ramdisk_offset", "0x02000000", "--tags_offset", "0x100",
           "--kernel", "zImage", "--ramdisk", "initramfs.cpio.gz", "--dt", dtb,
           "--cmdline", command_line, "--output", "boot-test.img"]
    subprocess.run(cmd, check=True, cwd=dest, stdout=sys.stderr)
    verify((dest / "boot-test.img").read_bytes(), kernel, ramdisk, dt, command_line)
