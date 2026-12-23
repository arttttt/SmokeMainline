# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the same sysfs reader and install policy as the app and helper."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class PowerTest(unittest.TestCase):
    def test_manager_power(self):
        app = Path(__file__).resolve().parents[1] / "rootfs/apps/mipad-manager"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            probe = root / "probe"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", app, "-x", "c++", "-", "-o", probe], input=r'''
#include "core/battery.hpp"
#include <iostream>
int main() {
    auto state = read_battery("supplies");
    switch (state.readiness()) {
    case UpdateIssue::none: std::cout << "ok"; break;
    case UpdateIssue::low: std::cout << "low"; break;
    case UpdateIssue::no_charge: std::cout << "idle"; break;
    case UpdateIssue::unknown_charge: std::cout << "unknown"; break;
    default: return 1;
    }
}
''', text=True, check=True)

            def expect(result):
                self.assertEqual(subprocess.check_output([probe], cwd=root, text=True), result)

            expect("unknown")
            battery = root / "supplies/gauge"
            charger = root / "supplies/input"
            for path, kind in [(battery, "Battery"), (charger, "USB")]:
                path.mkdir(parents=True)
                (path / "type").write_text(kind + "\n")
            for level, online, status, current, expected in [
                (30, 0, "Discharging", -50000, "ok"),
                (29, 0, "Discharging", -50000, "low"),
                (29, 0, "Charging", 50000, "low"),
                (29, 1, "Charging", 50000, "ok"),
                (29, 1, "Charging", -1000, "idle"),
                (29, 1, "Not charging", 0, "idle"),
                (29, 1, "Discharging", 1000, "idle"),
                (29, 1, "Charging", "", "idle"),
                (100, 1, "Full", 0, "ok"),
                ("", 1, "Charging", 1000, "unknown"),
                ("50x", 1, "Charging", 1000, "unknown"),
                (101, 1, "Charging", 1000, "unknown"),
            ]:
                with self.subTest(level=level, online=online, status=status, current=current):
                    (battery / "capacity").write_text(f"{level}\n")
                    (battery / "status").write_text(status + "\n")
                    (battery / "current_now").write_text(f"{current}\n")
                    (charger / "online").write_text(f"{online}\n")
                    expect(expected)
