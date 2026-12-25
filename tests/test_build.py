# SPDX-License-Identifier: GPL-2.0-only
"""Integration checks use a tiny Linux fixture, never a kernel compiler."""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import bootimg
import build
from recipe import BOOT_WATCHDOG_PATCH, RecipeError, USB_CONSOLE_PATCH, locked_base, series


class InputTests(unittest.TestCase):
    def test_bad_lock(self):
        for text in ("", "v7.3.9 deadbeef", "7.3 " + "1" * 40, "v7.3 " + "g" * 40):
            with self.subTest(text=text), self.assertRaises(RecipeError):
                locked_base(text)

    def test_paths_and_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "patches").mkdir()
            (root / "patches/a.patch").touch()
            for value in ("", "/etc/test.patch", "patches/../a.patch", "patches/n.patch",
                          "patches/a.patch\npatches/a.patch"):
                (root / "series").write_text(value)
                with self.subTest(value=value), self.assertRaises(RecipeError):
                    series(root)
            (root / "series").write_text("# config\n\npatches/a.patch\n")
            self.assertEqual(series(root), [Path("patches/a.patch")])
            with self.assertRaisesRegex(RecipeError, "Missing patch"):
                series(root, usb_console=True)
            (root / "series").write_text("# empty\n")
            with self.assertRaisesRegex(RecipeError, "Empty series"):
                series(root, usb_console=True)
            (root / "series").write_text(USB_CONSOLE_PATCH + "\n")
            with self.assertRaisesRegex(RecipeError, "optional USB console"):
                series(root)
            (root / "series").write_text("./" + BOOT_WATCHDOG_PATCH + "\n")
            with self.assertRaisesRegex(RecipeError, "optional boot watchdog"):
                series(root)

    def test_menu_uses_cli_actions(self):
        for key, action in [("1", ["--build", "--clean"]), ("2", ["--build"]),
                            ("3", ["--dtb"]), ("4", []), ("5", ["--check"]),
                            ("6", ["--build", "--boot-img"]),
                            ("7", ["--build", "--boot-watchdog"]),
                            ("8", ["--build", "--boot-gpu"])]:
            with patch("builtins.input", return_value=key), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build.menu(), action)

    def test_usb_console_selection(self):
        for keys, expected in [("u5", ["--check", "--usb-console"]),
                               ("u1", ["--build", "--clean", "--usb-console"]),
                               ("ud2", ["--build"]), ("u3", ["--dtb"])]:
            with patch("builtins.input", side_effect=keys), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build.menu(), expected)


# Validate the actual arguments, staging paths and handoff between invocations.
FAKE_MAKE = """#!/usr/bin/env python3
from pathlib import Path
import os, sys
args = sys.argv[1:]
def value(name):
    return next(x.split('=', 1)[1] for x in args if x.startswith(name+'='))
assert value('ARCH') == 'arm'
if os.getenv('LLVM'):
    assert value('LLVM') == '1'
    assert not any(x.startswith('CROSS_COMPILE=') for x in args)
else:
    assert value('CROSS_COMPILE') == 'fake-'
src, obj = Path(args[args.index('-C')+1]), Path(value('O'))
assert (src / 'arch/arm/configs/mocha_defconfig').is_file()
assert src != obj
if os.getenv('SIMULATE_FAILURE'):
    sys.exit(1)
if 'mocha_defconfig' in args:
    config = (src / 'arch/arm/configs/mocha_defconfig').read_text()
    if os.getenv('DROP_CONFIG'):
        config = config.replace('CONFIG_' + os.environ['DROP_CONFIG'] + '=y', '')
    (obj / '.config').write_text(config + 'CONFIG_MODULES=y\\n')
elif 'modules_install' in args:
    mods = Path(value('INSTALL_MOD_PATH')) / 'lib/modules/test'
    mods.mkdir(parents=True)
    (mods / 'wifi.ko').touch()
    (mods / 'build').symlink_to(obj)
else:
    target = 'nvidia/tegra124-xiaomi-mocha.dtb'
    assert target in args
    dtb = obj / 'arch/arm/boot/dts' / target
    dtb.parent.mkdir(parents=True, exist_ok=True)
    dtb.touch()
    if 'zImage' in args:
        assert 'modules' in args
        (obj / 'arch/arm/boot/zImage').touch()
        (obj / 'include/config').mkdir(parents=True, exist_ok=True)
        (obj / 'include/config/kernel.release').write_text('test')
"""


class WorkflowTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], env=self.env, cwd=self.repo,
                                       text=True).strip()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        tools = self.repo / "bin"
        tools.mkdir()
        for name, script in [("make", FAKE_MAKE), ("fake-gcc", "#!/bin/sh\necho test\n"),
                             ("clang", "#!/bin/sh\necho fixture-llvm\n")]:
            (tools / name).write_text(script)
            (tools / name).chmod(0o755)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "SMOKE_"))}
        self.env.update(PATH=str(tools) + os.pathsep + os.environ["PATH"], CI="false",
                        LLVM="", CROSS_COMPILE="fake-", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.repo / "Makefile").write_text(
            "VERSION = 9\nPATCHLEVEL = 1\nSUBLEVEL = 0\nEXTRAVERSION =\n")
        self.git("add", "Makefile")
        self.git("commit", "-qm", "Linux fixture")
        self.base = self.git("rev-parse", "HEAD")
        for name in ("build.sh", ".gitignore"):
            shutil.copy2(PROJECT / name, self.repo)
        shutil.copytree(PROJECT / "scripts", self.repo / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        # This fixture has no board sources. Give it its own matching series.
        (self.repo / "patches/board").mkdir(parents=True)
        (self.repo / "series").write_text("patches/board/0001.patch\n")
        (self.repo / "patches/board/0001.patch").write_text(
            "--- /dev/null\n+++ b/arch/arm/configs/mocha_defconfig\n"
            "@@ -0,0 +1,2 @@\n+CONFIG_SYSVIPC=y\n+CONFIG_NO_HZ_IDLE=y\n")
        usb = self.repo / USB_CONSOLE_PATCH
        usb.parent.mkdir()
        usb.write_text(
            "--- a/arch/arm/configs/mocha_defconfig\n+++ b/arch/arm/configs/mocha_defconfig\n"
            "@@ -1,2 +1,11 @@\n CONFIG_SYSVIPC=y\n CONFIG_NO_HZ_IDLE=y\n"
            "+CONFIG_USB_G_SERIAL=y\n+CONFIG_U_SERIAL_CONSOLE=y\n"
            "+CONFIG_USB_CHIPIDEA_UDC=y\n+CONFIG_CMDLINE_EXTEND=y\n"
            "+CONFIG_VT_CONSOLE=y\n+CONFIG_DRM_FBDEV_EMULATION=y\n"
            "+CONFIG_DRM_CLIENT_DEFAULT_FBDEV=y\n+CONFIG_FRAMEBUFFER_CONSOLE=y\n"
            "+CONFIG_FONT_TER16x32=y\n")
        (self.repo / "kernel.lock").write_text(f"v9.1 {self.base}\n")
        self.git("add", "build.sh", "scripts", "series", "patches", "kernel.lock", ".gitignore")
        self.git("commit", "-qm", "Patch fixture")
        self.head = self.git("rev-parse", "HEAD")
        self.git("tag", "smoke/snapshot")

    def cli(self, *args, code=0, **env):
        result = subprocess.run(["./build.sh", *args], cwd=self.repo, env={**self.env, **env},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        if code != 2:
            return json.loads(result.stdout)

    def test_check_and_historical_inputs(self):
        original = self.cli("--check")
        self.assertEqual(original["linux_commit"], self.base)
        self.assertFalse(original["dirty"])
        self.assertFalse((self.repo / ".smoke").exists())
        (self.repo / "series").write_text("patches/bad.patch\n")
        self.cli("--check", code=3)
        (self.repo / "patches/bad.patch").write_text("broken\n")
        self.cli("--check", code=4)
        self.assertEqual(original, self.cli("--check", "--ref", "smoke/snapshot"))
        self.assertEqual(original, self.cli("--check", CI="true"))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        self.assertEqual((self.repo / "series").read_text(), "patches/bad.patch\n")

    def test_series_depends_on_previous_patch(self):
        second = self.repo / "patches/display/0001.patch"
        second.parent.mkdir()
        path = "arch/arm/configs/mocha_defconfig"
        second.write_text(f"--- a/{path}\n+++ b/{path}\n@@ -1,2 +1,3 @@\n"
                          "+# fixture\n CONFIG_SYSVIPC=y\n CONFIG_NO_HZ_IDLE=y\n")
        original = self.cli("--check")
        order = self.repo / "series"
        first = order.read_text()
        order.write_text(first + "\npatches/display/0001.patch\n")
        modified = self.cli("--check")
        self.assertNotEqual(original["source_tree"], modified["source_tree"])
        self.assertTrue(modified["dirty"])
        order.write_text("patches/display/0001.patch\n\n" + first)
        self.cli("--check", code=4)

    def test_options_and_invalid_base(self):
        self.cli(code=2, CI="true")
        self.cli("--dtb", "--clean", code=2)
        self.cli("--dtb", "--usb-console", code=2)
        self.cli("--dtb", "--boot-img", code=2)
        self.cli("--dtb", "--boot-watchdog", code=2)
        self.cli("--check", "--ref", "HEAD", "--kernel", "v9.1", code=2)
        self.cli("--check", "--kernel", "v9.2", code=3)
        self.git("tag", "v9.1", "HEAD")
        self.cli("--check", code=3)

    def test_boot_image_preflight(self):
        for action in ("--check", "--build"):
            error = self.cli(action, "--boot-img", "--ref", "smoke/snapshot", code=3,
                             MKBOOTIMG="", BUSYBOX="")
            self.assertIn("MKBOOTIMG", error["error"])
        self.assertFalse((self.repo / ".smoke").exists())
        self.assertTrue(build.arguments(["--build", "--boot-img"]).usb_console)

    def boot_inputs(self):
        mkbootimg = self.repo / "bin/mkbootimg"
        mkbootimg.write_text("'--dt'\n")
        busybox = self.repo / "bin/busybox"
        elf = bytearray(84)
        elf[:6] = b"\x7fELF\x01\x01"
        struct.pack_into("<HH", elf, 16, 2, 40)
        struct.pack_into("<I", elf, 28, 52)
        struct.pack_into("<HH", elf, 42, 32, 1)
        struct.pack_into("<I", elf, 52, 1)
        busybox.write_bytes(elf)
        return dict(MKBOOTIMG=str(mkbootimg), BUSYBOX=str(busybox))

    def test_gpu_image_only_adds_payloads(self):
        env = self.boot_inputs()
        firmware = self.repo / "bin"
        for name in bootimg.GK20A:
            (firmware / (name + ".bin")).write_bytes(b"fixture")
        normal = self.cli("--check", "--boot-img", **env)
        gpu = self.cli("--check", "--boot-gpu", GK20A_FIRMWARE=str(firmware),
                       MESA_RUNTIME="", **env)
        self.assertFalse(normal["boot_gpu"])
        self.assertTrue(gpu["boot_gpu"])
        for key in ("source_tree", "config_blob", "patches"):
            self.assertEqual(normal[key], gpu[key])
        self.assertEqual(set(gpu["boot_image"]["input_sha256"]) -
                         set(normal["boot_image"]["input_sha256"]),
                         {name + ".bin" for name in bootimg.GK20A})

    def test_watchdog_check_and_replay(self):
        env = self.boot_inputs()
        normal = self.cli("--check", "--boot-img", **env)
        self.assertFalse(normal["boot_watchdog"])
        missing = self.cli("--check", "--boot-watchdog", code=3, **env)
        self.assertIn(BOOT_WATCHDOG_PATCH, missing["error"])
        extra = self.repo / BOOT_WATCHDOG_PATCH
        extra.write_text("--- /dev/null\n+++ b/drivers/watchdog/tegra_wdt.c\n"
                         "@@ -0,0 +1 @@\n+/* watchdog fixture */\n")
        self.git("add", BOOT_WATCHDOG_PATCH)
        self.git("commit", "-qm", "Add watchdog fixture")
        diag = self.cli("--check", "--boot-watchdog", **env)
        self.assertTrue(diag["boot_watchdog"])
        self.assertTrue(diag["usb_console"])
        self.assertNotEqual(diag["source_tree"], normal["source_tree"])
        self.assertEqual(diag["patches"][:-1], normal["patches"])
        self.assertEqual(diag["patches"][-1]["file"], BOOT_WATCHDOG_PATCH)
        self.assertIn("tegra_boot_watchdog=60", diag["boot_image"]["cmdline"])
        self.assertNotIn("watchdog", normal["boot_image"]["cmdline"])
        extra.write_text("malformed\n")
        self.cli("--check", "--boot-watchdog", code=4, **env)
        self.assertEqual(diag, self.cli("--check", "--boot-watchdog", "--ref", "HEAD", **env))
        self.assertEqual(normal["source_tree"], self.cli("--check", "--boot-img", **env)["source_tree"])

    def test_usb_console_build_and_replay(self):
        default = self.cli("--check")
        debug = self.cli("--check", "--usb-console", CI="true")
        self.assertFalse(default["usb_console"])
        self.assertTrue(debug["usb_console"])
        self.assertNotEqual(default["source_tree"], debug["source_tree"])
        self.assertNotEqual(default["config_blob"], debug["config_blob"])
        self.assertEqual(debug["patches"][:-1], default["patches"])
        self.assertEqual(debug["patches"][-1]["file"], USB_CONSOLE_PATCH)
        for option in ("U_SERIAL_CONSOLE", "FRAMEBUFFER_CONSOLE"):
            failed = self.cli("--build", "--usb-console", DROP_CONFIG=option, code=5)
            self.assertIn("CONFIG_" + option, failed["error"])
        self.assertFalse((self.repo / "output").exists())
        (self.repo / USB_CONSOLE_PATCH).write_text("broken\n")
        self.cli("--check", "--usb-console", code=4)
        out = self.cli("--build", "--usb-console", "--ref", "smoke/snapshot",
                       LLVM="1", CROSS_COMPILE="")
        result = Path(out["output"])
        info = json.loads((result / "build-info.json").read_text())
        self.assertEqual(info["source_tree"], debug["source_tree"])
        self.assertTrue(info["usb_console"])
        self.assertEqual(info["toolchain"], ["LLVM=1"])
        self.assertEqual(info["compiler"], "fixture-llvm")
        self.assertIn("CONFIG_USB_G_SERIAL=y", (result / ".config").read_text())
        normal = Path(self.cli("--build")["output"])
        self.assertNotIn("CONFIG_USB_G_SERIAL", (normal / ".config").read_text())

    def test_build_cache_and_outputs(self):
        full = Path(self.cli("--build", "--clean")["output"])
        self.assertTrue((full / "zImage").exists())
        self.assertTrue((full / "lib/modules/test/wifi.ko").exists())
        self.assertFalse((full / "lib/modules/test/build").is_symlink())
        info = json.loads((full / "build-info.json").read_text())
        self.assertIn("tegra124-xiaomi-mocha.dtb", info["sha256"])
        marker = self.repo / ".smoke/obj/keep"
        marker.touch()
        dtb = Path(self.cli("--dtb")["output"])
        self.assertTrue(marker.exists())
        self.assertTrue((dtb / "tegra124-xiaomi-mocha.dtb").exists())
        self.assertFalse((dtb / "zImage").exists())
        self.assertFalse((dtb / "lib").exists())
        self.cli("--build", "--clean", code=5, SIMULATE_FAILURE="1")
        self.assertFalse(marker.exists())
        output = self.repo / "output"
        self.assertEqual(set(output.iterdir()), {full, dtb})
        (output / "kernel-abcdefgh").mkdir()
        again = Path(self.cli("--build")["output"])
        self.assertEqual(set(output.iterdir()), {again, dtb, output / "kernel-abcdefgh"})
        self.assertFalse(self.git("status", "--porcelain", "--untracked-files=no"))
