# SPDX-License-Identifier: GPL-2.0-only
"""Read a SmokeMainline recipe and prepare Linux without changing any refs."""

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from dataclasses import dataclass

CONFIG = "arch/arm/configs/mocha_defconfig"
USB_CONSOLE_PATCH = "patches/optional/usb-console.patch"
GPU_PATCH = "patches/optional/gk20a.patch"
BOOT_WATCHDOG_PATCH = "patches/optional/boot-watchdog.patch"
VERSION = re.compile(r"v[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-rc[0-9]+)?")
SHA = re.compile(r"[0-9a-f]{40}")


class RecipeError(Exception):
    code = 3


class PatchError(RecipeError):
    code = 4


def git(repo, *args, env=None, data=None):
    cmd = ["git", "--no-replace-objects", "-c", "core.sparseCheckout=false",
           "-c", "core.splitIndex=false", "-c", "core.ignoreCase=false",
           "-c", "core.autocrlf=false", "-C", str(repo), *args]
    result = subprocess.run(cmd, env=env, input=data, capture_output=True)
    if result.returncode:
        raise RecipeError(result.stderr.decode(errors="replace").strip()
                          or f"git {args[0]} failed")
    return result.stdout.decode().strip()


def revision(repo, ref):
    """Only accept local project tags and unambiguous commit IDs."""
    target = ref if re.fullmatch(r"[a-fA-F0-9]{7,40}|HEAD", ref) else f"refs/tags/{ref}"
    if target.startswith("refs/"):
        git(repo, "check-ref-format", target)
    return git(repo, "rev-parse", "--verify", "--end-of-options", target + "^{commit}")


def locked_base(text):
    fields = text.split()
    if len(fields) != 2 or not VERSION.fullmatch(fields[0]) or not SHA.fullmatch(fields[1]):
        raise RecipeError("Expected a release tag and full commit ID in kernel.lock")
    return fields[0], fields[1]


def validate_version(repo, tag, commit):
    makefile = git(repo, "show", commit + ":Makefile")
    parts = dict(re.findall(r"^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)[ \t]*=[ \t]*(.*)$",
                            makefile, re.M))
    if not {"VERSION", "PATCHLEVEL", "SUBLEVEL", "EXTRAVERSION"} <= parts.keys():
        raise RecipeError(f"{commit} has no Linux version")
    version = f"v{parts['VERSION']}.{parts['PATCHLEVEL']}"
    if parts['SUBLEVEL'] != "0":
        version += "." + parts['SUBLEVEL']
    if tag != version + parts['EXTRAVERSION']:
        raise RecipeError(f"Linux version in {commit} does not match {tag}")


def linux_base(repo, recipe, override):
    if override:
        tag = "v" + override.removeprefix("v")
        if not VERSION.fullmatch(tag):
            raise RecipeError(f"Invalid Linux version: {override}")
        try:
            return tag, revision(repo, tag)
        except RecipeError as exc:
            raise RecipeError(f"Missing local Linux tag {tag}. Fetch it from stable first.") from exc

    tag, expected = locked_base((recipe / "kernel.lock").read_text())
    try:
        actual = revision(repo, expected)
    except RecipeError as exc:
        raise RecipeError(f"Missing Linux {tag} ({expected}). Fetch the full release "
                          "branch or its upstream tag.") from exc
    # A full clone has the Linux commit even without upstream tag objects.
    if actual != expected or (git(repo, "tag", "--list", tag)
                              and revision(repo, tag) != expected):
        raise RecipeError(f"Linux {tag} does not match kernel.lock")
    return tag, expected


def series(recipe, usb_console=False, boot_watchdog=False, boot_gpu=False):
    paths = []
    lines = [line.strip() for line in (recipe / "series").read_text().splitlines()]
    lines = [name for name in lines if name and not name.startswith("#")]
    if not lines:
        raise RecipeError("Empty series: the mocha defconfig patch is required")
    for path, enabled, name in ((USB_CONSOLE_PATCH, usb_console, "USB console"),
                                ("patches/optional/lp855x-readback.patch", usb_console,
                                 "LP855x diagnostics"),
                                (GPU_PATCH, boot_gpu, "GK20A"),
                                ("patches/optional/gk20a-supply.patch", boot_gpu, "GPU supply"),
                                ("patches/optional/tegra124-gpu-fuse.patch", boot_gpu, "GPU clock"),
                                ("patches/optional/nouveau-fuse.patch", boot_gpu, "Nouveau clock"),
                                ("patches/optional/nouveau-channel-progress.patch", boot_gpu,
                                 "Nouveau channel progress"),
                                (BOOT_WATCHDOG_PATCH, boot_watchdog, "boot watchdog")):
        if Path(path) in map(Path, lines):
            raise RecipeError(f"Keep the optional {name} patch out of the default series")
        if enabled:
            lines.append(path)
    for name in lines:
        rel = Path(name)
        if (rel.is_absolute() or ".." in rel.parts or rel.suffix != ".patch"
                or rel.parts[0] != "patches"
                or not (recipe / rel).resolve().is_relative_to(recipe.resolve())):
            raise RecipeError(f"Unsafe patch path: {name}")
        if rel in paths:
            raise RecipeError(f"Duplicate patch: {name}")
        if not (recipe / rel).is_file():
            raise RecipeError(f"Missing patch: {name}")
        paths.append(rel)
    return paths


def isolated_index(repo, temp):
    objects = temp / "objects"
    objects.mkdir()
    original = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    return dict(os.environ, GIT_INDEX_FILE=str(temp / "index"),
                GIT_OBJECT_DIRECTORY=str(objects),
                GIT_ALTERNATE_OBJECT_DIRECTORIES=original)


def extract(repo, env, destination):
    destination.mkdir()
    git(repo, "checkout-index", "--all", "--prefix=" + str(destination) + "/", env=env)


def export_recipe(repo, commit, temp):
    env = isolated_index(repo, temp)
    git(repo, "read-tree", commit, env=env)
    if not git(repo, "ls-files", "--", "build.sh", env=env):
        raise RecipeError("Selected ref does not contain a SmokeMainline build script")
    if not git(repo, "ls-files", "--", "kernel.lock", env=env):
        raise RecipeError("Selected ref has no kernel.lock")
    target = temp / "recipe"
    extract(repo, env, target)
    return target


@dataclass
class Prepared:
    index: dict
    info: dict
    patches: dict


def prepare(repo, recipe, temp, override=None, usb_console=False, boot_watchdog=False, boot_gpu=False):
    tag, base = linux_base(repo, recipe, override)
    validate_version(repo, tag, base)
    paths = series(recipe, usb_console, boot_watchdog, boot_gpu)
    env = isolated_index(repo, temp)
    git(repo, "read-tree", base, env=env)
    patches = {}
    for rel in paths:
        data = (recipe / rel).read_bytes()
        print(f"Applying {rel}", file=sys.stderr)
        try:
            git(repo, "apply", "--cached", "--whitespace=error", "-", env=env, data=data)
        except RecipeError as exc:
            raise PatchError(f"{rel}: {exc}") from exc
        patches[str(rel)] = data

    if not git(repo, "ls-files", "--", CONFIG, env=env):
        raise PatchError(f"The series did not produce {CONFIG}")
    tree = git(repo, "write-tree", env=env)
    info = {"linux": tag, "linux_commit": base, "source_tree": tree,
            "usb_console": usb_console, "boot_watchdog": boot_watchdog, "boot_gpu": boot_gpu,
            "config_blob": git(repo, "rev-parse", tree + ":" + CONFIG, env=env),
            "patches": [{"file": name, "sha256": hashlib.sha256(data).hexdigest()}
                        for name, data in patches.items()]}
    return Prepared(env, info, patches)
