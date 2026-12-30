# SPDX-License-Identifier: GPL-2.0-only
"""Package a temporary Mocha boot image with a separate legacy DT section."""

import base64
import gzip
import hashlib
import os
import re
from pathlib import Path
import struct
import subprocess
import sys

PAGE = 2048
RADIO_DIR = Path("rootfs/firmware/mocha")
MAX_SIZE = 20 * 1024 * 1024
CMDLINE = "rdinit=/init fbcon=font:TER16x32 consoleblank=0 panic=10"
PUBLIC_ARGS = CMDLINE + " console=tty0 quiet"
DEBIAN_ARGS = "rdinit=/init fbcon=font:TER16x32 console=tty0 console=ttyS0,115200n8 consoleblank=0 panic=10"
WATCHDOG_ARGS = ("watchdog.handle_boot_enabled=0 tegra_boot_watchdog=60 "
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
file /bin/taps taps 0755 0 0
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


MESA_FILES = ("probe", "dri_gbm.so", "ld-linux-armhf.so.3", "libc.so.6", "libm.so.6",
              "libgcc_s.so.1", "libstdc++.so.6", "libdrm.so.2", "libexpat.so.1", "libz.so.1",
              "libEGL.so.1", "libGLESv2.so.2", "libgbm.so.1")
GK20A = ("fecs_data", "fecs_inst", "gpccs_data", "gpccs_inst",
         "sw_bundle_init", "sw_ctx", "sw_method_init", "sw_nonctx")


def mesa_files(names):
    gallium = [name for name in names if re.fullmatch(r"libgallium-[0-9]+[.][0-9]+[.][0-9]+[.]so", name)]
    if len(gallium) != 1:
        raise ValueError("Expected one versioned libgallium library from SmokeMesa")
    return (*MESA_FILES, gallium[0])


def debian_key():
    path = Path(os.environ.get("SMOKE_SSH_KEY", ""))
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Set SMOKE_SSH_KEY to an absolute Ed25519 public key path")
    data = path.read_bytes().strip()
    fields = data.split()
    if b"\n" in data or len(fields) < 2 or fields[0] != b"ssh-ed25519":
        raise ValueError("Expected a single Ed25519 public key")
    blob = base64.b64decode(fields[1], validate=True)
    if len(blob) != 51 or blob[:19] != struct.pack(">I", 11) + fields[0] + struct.pack(">I", 32):
        raise ValueError("Malformed Ed25519 public key")
    return b" ".join(fields[:2]) + b"\n"


def firmware_bytes(path):
    if path.is_file():
        return path.read_bytes()
    compressed = Path(str(path) + ".zst")
    if compressed.is_file():
        return subprocess.check_output(["zstd", "-dc", compressed])
    raise ValueError(f"Missing firmware: {path} or {compressed}")


def vic_firmware():
    # Match the Tegra124 image in linux-firmware, not a later VIC revision.
    gpu = Path(os.environ.get("GK20A_FIRMWARE", "/lib/firmware/nvidia/gk20a"))
    path = gpu.parent / "tegra124/vic03_ucode.bin"
    blob = firmware_bytes(path)
    if hashlib.sha256(blob).hexdigest() != (
            "eff9e844759c91f1983ba343f21e40228daa5efca7c873cc288f2c1fbd2c1de2"):
        raise ValueError(f"Unexpected VIC03 firmware: {path}")
    for directory in (path.parent, gpu.parent, gpu.parent.parent,
                      gpu.parent.parent / "LICENSES",
                      Path("/usr/share/licenses/linux-firmware-nvidia"),
                      Path("/usr/share/licenses/linux-firmware")):
        license_path = directory / "LICENCE.nvidia"
        if license_path.is_file():
            license_data = license_path.read_bytes()
            if hashlib.sha256(license_data).hexdigest() != (
                    "bc5225a57f49c5249dcf238e4ae6437811677a2a8a7f579c3d839e058653ee44"):
                raise ValueError(f"Unexpected NVIDIA license: {license_path}")
            return {path.name: blob, license_path.name: license_data}
    raise ValueError(f"Place LICENCE.nvidia next to {path}")


def inputs(boot_gpu=False, *, include_mesa=True):
    tools = {}
    for key in ("MKBOOTIMG", "BUSYBOX"):
        path = Path(os.environ.get(key, ""))
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"Set {key} to an absolute file path for --boot-img")
        tools[key] = path.read_bytes()
    check_busybox(tools["BUSYBOX"])
    if b"'--dt'" not in tools["MKBOOTIMG"] and b'"--dt"' not in tools["MKBOOTIMG"]:
        raise ValueError("MKBOOTIMG must be the Mocha Python tool with --dt support")
    if boot_gpu:
        root = Path(os.environ.get("GK20A_FIRMWARE", "/lib/firmware/nvidia/gk20a"))
        for name in GK20A:
            path = root / (name + ".bin")
            data = firmware_bytes(path)
            if not data:
                raise ValueError(f"Empty GPU firmware: {name}")
            tools[path.name] = data
        if include_mesa and os.environ.get("MESA_RUNTIME"):
            runtime = Path(os.environ["MESA_RUNTIME"])
            for file in mesa_files(p.name for p in runtime.iterdir()):
                tools[file] = (runtime / file).read_bytes()
    return tools


def bluetooth_patchram(recipe):
    board = recipe / RADIO_DIR
    expected = {name: digest for digest, name in
                (line.split() for line in (board / "SHA256SUMS").read_text().splitlines())}
    path = board / "bcm4350.hcd"
    blob = path.read_bytes()
    if not blob or hashlib.sha256(blob).hexdigest() != expected.get(path.name):
        raise ValueError("Unexpected Mi Pad Bluetooth patchram")
    return blob


def gpu_files(modules, work, tools):
    # Use only the modules installed from this build, in dependency order.
    deps = {}
    for line in (modules / "modules.dep").read_text().splitlines():
        file, required = line.split(":", 1)
        deps[file] = required.split()
    targets = [name for name in deps if name.endswith("/nouveau.ko")]
    if len(targets) != 1:
        raise ValueError("Expected one uncompressed nouveau.ko in modules.dep")
    lines = ["dir /gpu 0755 0 0"]
    loaded = set()
    strip = os.environ.get("STRIP") or ("llvm-strip" if os.environ.get("LLVM")
                                        else os.environ.get("CROSS_COMPILE", "arm-linux-gnueabihf-") + "strip")

    def add_module(path):
        if path in loaded:
            return
        for dep in deps[path]:
            add_module(dep)
        name = f"{len(loaded):02d}-" + Path(path).name
        subprocess.run([strip, "--strip-debug", "-o", work / name, modules / path], check=True)
        lines.append(f"file /gpu/{name} {name} 0644 0 0")
        loaded.add(path)

    add_module(targets[0])
    for directory in ("lib", "lib/firmware", "lib/firmware/nvidia", "lib/firmware/nvidia/gk20a"):
        lines.append(f"dir /{directory} 0755 0 0")
    for name in GK20A:
        file = name + ".bin"
        (work / file).write_bytes(tools[file])
        lines.append(f"file /lib/firmware/nvidia/gk20a/{file} {file} 0644 0 0")
    if "probe" in tools:
        for directory in ("usr", "usr/lib", "usr/lib/gbm"):
            lines.append(f"dir /{directory} 0755 0 0")
        for file in mesa_files(tools):
            folder = {"probe": "bin", "dri_gbm.so": "usr/lib/gbm"}.get(file, "lib")
            (work / file).write_bytes(tools[file])
            lines.append(f"file /{folder}/{file} {file} 0755 0 0")
    return ("\n".join(lines) + "\n").encode()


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


def build_helper(cc, obj, recipe, work, source):
    # Use the same compiler and generated ARM syscall numbers as the kernel.
    src = obj.parent / "src"
    target = ["--target=arm-linux-gnueabihf", "-fuse-ld=lld"] if os.environ.get("LLVM") else []
    subprocess.run([cc, *target, "-marm", "-march=armv7-a", "-mfpu=vfpv3-d16",
                    "-nostdlib", "-static", "-Wl,--build-id=none", "-nostdinc",
                    "-I", src / "arch/arm/include/uapi", "-I", src / "include/uapi",
                    "-I", obj / "arch/arm/include/generated/uapi",
                    "-O2", "-ffreestanding", "-fomit-frame-pointer", "-fno-stack-protector",
                    recipe / "scripts" / source, "-o", work / Path(source).stem],
                   check=True, stdout=sys.stderr)


def package(dest, dtb, obj, recipe, tools, temp, command_line, cc):
    kernel = (dest / "zImage").read_bytes()
    dt = (dest / dtb).read_bytes()
    validate_payloads(kernel, dt)

    work = temp / "boot"
    work.mkdir()
    public = command_line == PUBLIC_ARGS
    manifest = MANIFEST
    if public:
        manifest = manifest.split(b"file /bin/taps ")[0] + b"file /init init 0755 0 0\ndir /debian 0755 0 0\n"
        if "host.pub" in tools or "probe" in tools:
            raise ValueError("Unexpected development payload in public image")
    if "fecs_data.bin" in tools:
        release = (obj / "include/config/kernel.release").read_text().strip()
        manifest += gpu_files(dest / "lib/modules" / release, work, tools)
    if "vic03_ucode.bin" in tools:
        manifest += b"dir /lib/firmware/nvidia/tegra124 0755 0 0\n"
        for name in ("vic03_ucode.bin", "LICENCE.nvidia"):
            (work / name).write_bytes(tools[name])
            manifest += f"file /lib/firmware/nvidia/tegra124/{name} {name} 0644 0 0\n".encode()
    if "bcm4350.hcd" in tools:
        (work / "bcm4350.hcd").write_bytes(tools["bcm4350.hcd"])
        manifest += b"dir /lib/firmware/brcm 0755 0 0\n"
        manifest += b"file /lib/firmware/brcm/BCM4354.xiaomi,mocha.hcd bcm4350.hcd 0644 0 0\n"
    if "host.pub" in tools:
        (work / "host.pub").write_bytes(tools["host.pub"])
        manifest += b"dir /debian 0755 0 0\nfile /host.pub host.pub 0600 0 0\n"
    # The early reset diagnostic deliberately leaves its running timer alone.
    if command_line == CMDLINE:
        build_helper(cc, obj, recipe, work, "keepalive.c")
        manifest += b"file /bin/keepalive keepalive 0755 0 0\n"
    build_helper(cc, obj, recipe, work, "bootloader.S")
    if not public:
        build_helper(cc, obj, recipe, work, "taps.c")
        (work / "control").write_bytes((recipe / "scripts/control").read_bytes())
    (work / "busybox").write_bytes(tools["BUSYBOX"])
    (work / "mkbootimg").write_bytes(tools["MKBOOTIMG"])
    init = "init-debian" if public or "host.pub" in tools else "init"
    (work / "init").write_bytes((recipe / "scripts" / init).read_bytes())
    subprocess.run([obj / "usr/gen_init_cpio", "-t", "0", "-o", "init.cpio", "-"],
                   cwd=work, input=manifest, check=True, stdout=sys.stderr)
    ramdisk = gzip.compress((work / "init.cpio").read_bytes(), mtime=0)
    (dest / "initramfs.cpio.gz").write_bytes(ramdisk)
    cmd = [sys.executable, work / "mkbootimg", "--header_version", "0",
           "--base", "0x10000000", "--pagesize", str(PAGE), "--kernel_offset", "0x8000",
           "--ramdisk_offset", "0x02000000", "--tags_offset", "0x100",
           "--kernel", "zImage", "--ramdisk", "initramfs.cpio.gz", "--dt", dtb,
           "--cmdline", command_line, "--output", "boot-test.img"]
    subprocess.run(cmd, check=True, cwd=dest, stdout=sys.stderr)
    verify((dest / "boot-test.img").read_bytes(), kernel, ramdisk, dt, command_line)
