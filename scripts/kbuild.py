# SPDX-License-Identifier: GPL-2.0-only
"""Run ARM Kbuild in an isolated cache and publish complete output sets."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import bootimg
from recipe import extract

DTB = "nvidia/tegra124-xiaomi-mocha.dtb"


def compiler_options():
    llvm = os.environ.get("LLVM", "")
    if llvm:
        # Match Kbuild's LLVM=1, LLVM=/path/ and LLVM=-N syntax.
        cc = (llvm if llvm.endswith("/") else "") + "clang"
        if llvm.startswith("-"):
            cc += llvm
        options = [f"LLVM={llvm}"]
        if os.environ.get("CROSS_COMPILE"):
            options.append("CROSS_COMPILE=" + os.environ["CROSS_COMPILE"])
    else:
        prefix = os.environ.get("CROSS_COMPILE", "arm-linux-gnueabihf-")
        cc = prefix + "gcc"
        options = [f"CROSS_COMPILE={prefix}"]
    return cc, options


def toolchain():
    cc, options = compiler_options()
    version = subprocess.check_output([cc, "--version"], text=True).splitlines()[0]
    return options, version


def sync_source(repo, prepared, temp, cache, clean, options, compiler):
    # All deletions and synchronization stay inside a script-owned cache.
    identity = [prepared.info["linux_commit"], prepared.info["config_blob"], options, compiler]
    stamp = cache / "inputs.json"
    for folder in (cache / "src", cache / "obj"):
        if folder.is_symlink() or (folder.exists() and not stamp.is_file()):
            raise RuntimeError(f"Not a managed build directory: {folder}")
    if clean or not stamp.is_file() or json.loads(stamp.read_text()) != identity:
        for folder in (cache / "src", cache / "obj"):
            if folder.exists():
                shutil.rmtree(folder)
    src, obj = cache / "src", cache / "obj"
    incoming = temp / "linux"
    extract(repo, prepared.index, incoming)
    if src.exists():
        # Leave mtimes intact for files whose contents did not change.
        subprocess.run(["rsync", "-rlpc", "--delete", str(incoming) + "/", str(src) + "/"],
                       check=True, stdout=sys.stderr)
    else:
        incoming.rename(src)
    stamp.write_text(json.dumps(identity))
    obj.mkdir(exist_ok=True)
    return src, obj


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_outputs(dest, obj, prepared, recipe, action, tools, temp):
    boot = obj / "arch/arm/boot"
    shutil.copy2(boot / "dts" / DTB, dest)
    if action == "build":
        shutil.copy2(boot / "zImage", dest)
        release = (obj / "include/config/kernel.release").read_text().strip()
        modules = dest / "lib/modules" / release
        if not modules.is_dir():
            raise RuntimeError(f"No installed modules for {release}")
        # A modules_install symlink to the build host is useless on the target.
        if (modules / "build").is_symlink():
            (modules / "build").unlink()
        prepared.info["kernel_release"] = release
        if tools:
            bootimg.package(dest, Path(DTB).name, obj, recipe, tools, temp,
                            prepared.info["boot_image"]["cmdline"], compiler_options()[0])
    shutil.copy2(obj / ".config", dest)
    if prepared.info["dirty"]:
        snapshot = dest / "inputs"
        for name in ("build.sh", "kernel.lock", "series", *prepared.patches):
            file = snapshot / name
            file.parent.mkdir(parents=True, exist_ok=True)
            if name in prepared.patches:
                file.write_bytes(prepared.patches[name])
            else:
                shutil.copy2(recipe / name, file)
        shutil.copytree(recipe / "scripts", snapshot / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        if prepared.info.get("boot_debian"):
            shutil.copytree(recipe / bootimg.RADIO_DIR, snapshot / bootimg.RADIO_DIR)
    prepared.info["sha256"] = {
        str(path.relative_to(dest)): checksum(path)
        for path in sorted(dest.rglob("*")) if path.is_file() and not path.is_symlink()
    }
    (dest / "build-info.json").write_text(json.dumps(prepared.info, indent=2) + "\n")


def remove_previous(final, action):
    """Keep one result per action. A new one replaces it, whatever it was built from."""
    name = re.compile(rf"v[^/]+-[0-9a-f]{{12}}-{action}-[a-z0-9_]{{8}}")
    for old in list(final.parent.iterdir()):
        if old != final and name.fullmatch(old.name) and not old.is_symlink():
            shutil.rmtree(old)


def build(repo, recipe, prepared, temp, action, clean, tools):
    options, compiler = toolchain()
    jobs = int(os.environ.get("JOBS") or os.cpu_count() or 1)
    if jobs < 1:
        raise ValueError("JOBS must be positive")
    cache = repo / ".smoke"
    if any(c.isspace() or c in ":%" for c in str(cache)):
        raise ValueError("Kbuild needs a path without whitespace, colon or percent")
    environment = dict(os.environ, GIT_CEILING_DIRECTORIES=str(cache), LC_ALL="C",
                       KCONFIG_WARN_UNKNOWN_SYMBOLS="1", KCONFIG_WERROR="1")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                "KCONFIG_CONFIG", "KBUILD_OUTPUT", "KBUILD_EXTMOD", "KBUILD_EXTMOD_OUTPUT",
                "MODLIB", "INSTALL_MOD_PATH", "MAKEFLAGS", "MAKEFILES"):
        environment.pop(key, None)
    prepared.info.update(compiler=compiler, toolchain=options, action=action, clean=clean)
    with (cache / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        src, obj = sync_source(repo, prepared, temp, cache, clean, options, compiler)

        def make(*targets):
            cmd = ["make", "-C", str(src), f"O={obj}", "ARCH=arm", *options,
                   "LOCALVERSION=-smoke-" + prepared.info["source_tree"][:12],
                   f"-j{jobs}", *targets]
            subprocess.run(cmd, check=True, env=environment, stdout=sys.stderr)

        make("mocha_defconfig")
        if prepared.info.get("boot_debian"):
            config = (obj / ".config").read_text().splitlines()
            for option in ("FRAMEBUFFER_CONSOLE", "FONT_TER16x32", "USB_CONFIGFS_ECM",
                           "IPV6", "EXT4_FS", "MMC_BLOCK", "TEGRA_WATCHDOG"):
                if f"CONFIG_{option}=y" not in config:
                    raise RuntimeError(f"Debian requires built-in CONFIG_{option}")
            if prepared.info.get("public"):
                for option in ("DEBUG_LL", "TEGRA_DEBUG_UARTD", "EARLY_PRINTK",
                               "SERIAL_8250_CONSOLE", "CMDLINE_EXTEND"):
                    if f"CONFIG_{option}=y" in config:
                        raise RuntimeError(f"Unexpected CONFIG_{option} in public kernel")
                if "CONFIG_SERIAL_TEGRA=y" not in config:
                    raise RuntimeError("The Bluetooth UART needs CONFIG_SERIAL_TEGRA")
        if prepared.info["usb_console"]:
            config = (obj / ".config").read_text().splitlines()
            required = ("USB_CHIPIDEA_UDC", "USB_G_SERIAL", "U_SERIAL_CONSOLE",
                        "CMDLINE_EXTEND", "VT_CONSOLE", "DRM_FBDEV_EMULATION",
                        "DRM_CLIENT_DEFAULT_FBDEV", "FRAMEBUFFER_CONSOLE", "FONT_TER16x32")
            if tools:
                required += ("BLK_DEV_INITRD", "RD_GZIP", "BINFMT_ELF", "BINFMT_SCRIPT",
                             "DEVTMPFS", "PROC_FS", "SYSFS", "PRINTK", "DRM_TEGRA",
                             "DRM_PANEL_SHARP_LQ079L1SX01", "BACKLIGHT_LP855X")
            if prepared.info["boot_watchdog"]:
                required += ("TEGRA_WATCHDOG", "WATCHDOG_CORE", "PSTORE", "PSTORE_CONSOLE",
                             "PSTORE_RAM", "PRINTK_TIME", "KALLSYMS")
            for option in required:
                if f"CONFIG_{option}=y" not in config:
                    raise RuntimeError(f"Debug consoles require built-in CONFIG_{option}")
        if action == "dtb":
            make(DTB)
        else:
            make("zImage", DTB, "modules")

        output = repo / "output"
        output.mkdir(exist_ok=True)
        prefix = f"{prepared.info['linux']}-{prepared.info['source_tree'][:12]}-{action}-"
        with tempfile.TemporaryDirectory(dir=output, prefix=".staging-") as directory:
            dest = Path(directory)
            if action == "build":
                make(f"INSTALL_MOD_PATH={dest}", "modules_install")
            save_outputs(dest, obj, prepared, recipe, action, tools, temp)
            final = output / (prefix + dest.name.removeprefix(".staging-"))
            dest.rename(final)
            remove_previous(final, action)
            return final
