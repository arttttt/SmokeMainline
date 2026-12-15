# SPDX-License-Identifier: GPL-2.0-only
"""Interactive and non-interactive entry points for the same build pipeline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import bootimg
import kbuild
from recipe import RecipeError, export_recipe, git, locked_base, prepare, revision

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = {"1": ["--build", "--clean"], "2": ["--build"], "3": ["--dtb"],
           "5": ["--check"], "6": ["--build", "--boot-img"],
           "7": ["--build", "--boot-watchdog"], "8": ["--build", "--boot-gpu"],
           "9": ["--build", "--boot-debian"]}


def arguments(argv):
    parser = argparse.ArgumentParser(prog="./build.sh", description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    for name, description in (
        ("build", "build the kernel, DTB and modules"),
        ("dtb", "build only the tablet DTB"),
        ("check", "apply the patch series without compiling"),
    ):
        modes.add_argument("--" + name, dest="action", action="store_const",
                           const=name, help=description)
    parser.add_argument("--clean", action="store_true", help="start --build with an empty cache")
    parser.add_argument("--usb-console", action="store_true",
                        help="include the CDC ACM console patch for --check or --build")
    parser.add_argument("--boot-img", action="store_true",
                        help="include debug consoles and package a test image with --build, "
                             "or validate its inputs with --check")
    parser.add_argument("--boot-watchdog", action="store_true",
                        help="include --boot-img and arm a 60-second reset during early boot")
    parser.add_argument("--boot-gpu", action="store_true",
                        help="package --boot-img with Nouveau, GK20A firmware and optional Mesa tools")
    parser.add_argument("--boot-debian", action="store_true",
                        help="package the normal kernel for a Debian installation on userdata")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--ref", help="run a trusted patch revision (tag or commit)")
    inputs.add_argument("--kernel", help="try a local Linux release tag without changing the lock")
    args = parser.parse_args(argv)
    if args.clean and args.action != "build":
        parser.error("--clean requires --build")
    if args.boot_debian and (args.usb_console or args.boot_watchdog or args.boot_gpu or args.boot_img):
        parser.error("--boot-debian uses the normal kernel and its own initramfs")
    if args.boot_watchdog or args.boot_gpu:
        args.boot_img = True
    if args.boot_img:
        args.usb_console = True
    if (args.usb_console or args.boot_debian) and args.action == "dtb":
        parser.error("boot images and USB consoles require --check or --build")
    if args.ref == "" or args.kernel == "":
        parser.error("the selected version must not be empty")
    return args


def menu():
    selection = []
    usb_console = False
    while True:
        base, _ = locked_base((ROOT / "kernel.lock").read_text())
        print(f"\nSmokeMainline | {' '.join(selection) or base + ' | working tree'}")
        print("1  Clean build\n2  Incremental build\n3  DTB only\n4  Exit\n5  Check patches")
        print("6  Build test boot.img with display and USB logs (no device access)")
        print("7  Build test boot.img with verbose logs and a 60-second watchdog reset")
        print("8  Package test boot.img with Nouveau and GPU firmware")
        print("9  Package Debian boot.img with USB networking and Nouveau")
        print("R  Select patch revision    K  Try Linux version    D  Use defaults")
        print(f"U  USB console for builds and checks [{'on' if usb_console else 'off'}]")
        key = input("Choice: ").strip().lower()
        if key == "4":
            return []
        if key in ACTIONS:
            extra = ["--usb-console"] if usb_console and key in ("1", "2", "5") else []
            return ACTIONS[key] + selection + extra
        if key in ("r", "k"):
            prompt = "Trusted tag or commit: " if key == "r" else "Linux release tag: "
            value = input(prompt).strip()
            if value:
                selection = ["--ref" if key == "r" else "--kernel", value]
        elif key == "u":
            usb_console = not usb_console
        elif key == "d":
            selection = []
            usb_console = False
        else:
            print("Unknown choice", file=sys.stderr)


def run_snapshot(repo, ref, args):
    # A historical build must use the historical scripts too.
    commit = revision(repo, ref)
    print(f"Using patch revision {commit}", file=sys.stderr)
    with tempfile.TemporaryDirectory(prefix="smoke-recipe-") as directory:
        snapshot = export_recipe(repo, commit, Path(directory))
        env = dict(os.environ, SMOKE_REPO=str(repo), SMOKE_REVISION=commit)
        cmd = [str(snapshot / "build.sh"), "--" + args.action]
        if args.clean:
            cmd.append("--clean")
        if args.boot_debian:
            cmd.append("--boot-debian")
        if args.boot_gpu:
            cmd.append("--boot-gpu")
        if args.boot_watchdog:
            cmd.append("--boot-watchdog")
        elif args.boot_img:
            cmd.append("--boot-img")
        elif args.usb_console:
            cmd.append("--usb-console")
        return subprocess.run(cmd, env=env, cwd=snapshot).returncode


def emit(data, interactive):
    if interactive:
        print(f"{data['status']} | {data['linux']} | {data['source_tree'][:12]}")
        if "output" in data:
            print(data["output"])
    else:
        print(json.dumps(data, separators=(",", ":")))


def main(argv):
    ci = os.environ.get("CI", "").lower() not in ("", "0", "no", "false")
    interactive = not argv and not ci and sys.stdin.isatty() and sys.stdout.isatty()
    stage = "inputs"
    try:
        if interactive:
            argv = menu()
            if not argv:
                return 0
        args = arguments(argv)
        repo = Path(os.environ.get("SMOKE_REPO", ROOT)).resolve()
        archived = os.environ.get("SMOKE_REVISION")
        if args.ref or (ci and not archived):
            return run_snapshot(repo, args.ref or "HEAD", args)

        commit = archived or revision(repo, "HEAD")
        public = args.boot_debian and not os.environ.get("SMOKE_SSH_KEY")
        if args.boot_debian:
            tools = bootimg.inputs(True, include_mesa=False)
            board = os.environ.get("SMOKE_WIRELESS")
            if board:
                tools["bcm4350.hcd"] = bootimg.bluetooth_patchram(
                    Path(board), ROOT / "rootfs/public/wireless.sha256")
            elif public:
                raise ValueError("Set SMOKE_WIRELESS to the Mi Pad wireless firmware directory")
            if not public:
                tools["host.pub"] = bootimg.debian_key()
        else:
            tools = bootimg.inputs(args.boot_gpu) if args.boot_img else None
        dirty = not archived and bool(git(repo, "status", "--porcelain", "--",
                                          "build.sh", "scripts", "series", "patches", "kernel.lock"))
        cache = None
        if args.action != "check":
            cache = repo / ".smoke"
            if cache.is_symlink() or (repo / "output").is_symlink():
                raise RecipeError("Build directories cannot be symlinks")
            cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="smoke-prep-", dir=cache) as directory:
            temp = Path(directory)
            stage = "prepare"
            result = prepare(repo, ROOT, temp, args.kernel, usb_console=args.usb_console,
                             boot_watchdog=args.boot_watchdog, public=public)
            result.info.update(patches_commit=commit, dirty=bool(dirty),
                               kernel_override=bool(args.kernel), boot_gpu=args.boot_gpu)
            if args.boot_debian:
                result.info["boot_debian"] = True
                result.info["public"] = public
            if tools:
                result.info["boot_image"] = {
                    "file": "boot-test.img",
                    "cmdline": (bootimg.PUBLIC_ARGS if public else
                                bootimg.DEBIAN_ARGS if args.boot_debian
                                else bootimg.cmdline(args.boot_watchdog)),
                    "input_sha256": {key: hashlib.sha256(data).hexdigest()
                                     for key, data in tools.items()}}
            print(f"Linux {result.info['linux']} | source {result.info['source_tree'][:12]}",
                  file=sys.stderr)
            if args.action == "check":
                summary = dict(result.info, status="prepared")
            else:
                stage = "build"
                dest = kbuild.build(repo, ROOT, result, temp, args.action, args.clean, tools)
                summary = dict(result.info, status="built", output=str(dest), action=args.action)
            emit(summary, interactive)
            return 0
    except (OSError, ValueError, RecipeError, RuntimeError, subprocess.CalledProcessError) as exc:
        code = exc.code if isinstance(exc, RecipeError) else (5 if stage == "build" else 3)
        print(f"{stage}: {exc}", file=sys.stderr)
        if not interactive:
            print(json.dumps({"status": "error", "stage": stage, "code": code, "error": str(exc)}))
        return code


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
