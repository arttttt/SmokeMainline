# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the same package selection used before download and at offline install."""
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


class SystemPackagesTest(unittest.TestCase):
    def test_device_package_plan(self):
        if not shutil.which("pkg-config") or subprocess.call(["pkg-config", "--exists", "gio-2.0"]):
            self.skipTest("Requires GLib development headers")
        app = Path(__file__).resolve().parents[1] / "rootfs/apps/mipad-manager"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "gio-2.0"], text=True)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, 'tools/check-messages.py', Path(tmp) / 'messages.inc'],
                           cwd=app, check=True)
            exe = Path(tmp) / 'plan'
            subprocess.run(['c++', '-std=c++17', '-I', app, '-I', tmp, '-x', 'c++', '-', '-o', exe,
                            *shlex.split(flags)], check=True, text=True, input=r'''
#include "core/system.hpp"
#include <cassert>
int main() {
    string charge = "smokemainline-system-usb-charge", wifi = "smokemainline-system-wifi";
    Asset first{charge + ".deb", "abc", "2026.12.16", 512};
    Asset added{wifi + ".deb", "def", "2026.12.17", 1024};
    Asset retired{charge + ".deb", {}, "remove", 0};
    Asset updated{charge + ".deb", "ghi", "2026.12.16.2", 700};
    Inventory owns{{charge, first.version}};
    PackageStates installed{{charge, {first.version, system_package, "installed"}}};
    auto plan = plan_system({first}, {}, {});
    assert(plan.downloads.size() == 1 && plan.remove.empty());
    plan = plan_system({first, added}, owns, installed);
    assert(plan.downloads.size() == 1 && plan.downloads[0].filename == added.filename);
    plan = plan_system({updated}, owns, installed);
    assert(plan.downloads.size() == 1 && plan.actions.find(updated.version) != string::npos);
    plan = plan_system({retired, added}, owns, installed);
    assert(plan.remove == std::vector<string>{charge} && plan.downloads.size() == 1);
    assert(plan_system({retired}, {}, installed).remove.empty());
    assert(plan_system({retired}, owns, {}).remove.empty());
    assert(plan_system({first}, owns, installed).downloads.empty());
    auto reject = [&](std::vector<Asset> items) {
        try { plan_system(items, owns, installed); } catch (const std::runtime_error &) { return; }
        assert(false);
    };
    reject({});
    reject({first, first});
    reject({first, {"libc6.deb", {}, "remove", 0}});
    reject({first, {"smokemainline-system-../a.deb", {}, "remove", 0}});
    installed[charge] = {first.version, charge, "half-installed"};
    assert(plan_system({first}, owns, installed).downloads.size() == 1);
    installed[charge].state = "installed";
    installed[charge].source = "administrator";
    reject({retired});
    installed[charge] = {"2027.01.01", system_package, "installed"};
    reject({retired});
    assert(display_version("system", "2026.12.16.3", "2026.12.16.3") == "2026.12.16.3");
}
''')
            subprocess.run([exe], check=True)
