# SPDX-License-Identifier: GPL-2.0-only
"""Exercise Mocha CORE profiles on compiled DTBs, without changing the boot DTB."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_core_dvfs import Board, CORE, PMC, SMPS7, selector
else:
    from test_core_dvfs import Board, CORE, PMC, SMPS7, selector

TABLE = "/opp-table-core"


def profile(dt):
    """Return OPP levels and exact setpoints, ordered by request."""
    if "xiaomi,mocha" not in dt.read("-t", "s", dt.path, "/", "compatible"):
        raise ValueError("unqualified board")
    if (dt.cell(PMC, "core-supply") != dt.cell(SMPS7, "phandle") or
            dt.cell(CORE, "operating-points-v2") != dt.cell(TABLE, "phandle") or
            "ti,smps-range" in dt.read("-p", dt.path, SMPS7)):
        raise ValueError("unexpected supply, OPP table or SMPS7 range")
    low = dt.cell(SMPS7, "regulator-min-microvolt")
    high = dt.cell(SMPS7, "regulator-max-microvolt")
    step = dt.cell(SMPS7, "regulator-max-step-microvolt")
    delay = dt.cell(SMPS7, "regulator-settling-time-us")
    if not 10000 <= step <= 0x7fffffff or not 0 < delay <= 0x7fffffff:
        raise ValueError("invalid step or delay")

    rows = sorted((dt.cell(n, "opp-level"), dt.cell(n, "opp-microvolt"))
                  for n in dt.children(TABLE))
    last_level = last_uv = 0
    for level, uv in rows:
        if not (last_level < level <= uv and low <= uv <= high and last_uv <= uv):
            raise ValueError("invalid CORE OPP")
        selector(uv, uv)
        last_level, last_uv = level, uv
    if not rows or last_level != last_uv:
        raise ValueError("missing exact nominal OPP")
    return rows


def target(rows, request):
    if not request:
        return rows[-1][1]
    for level, uv in rows:
        if level >= request:
            return uv
    raise ValueError("vote exceeds nominal")


def write(path, node, key, *values):
    subprocess.run(["fdtput", "-t", "u", path, node, key, *map(str, values)], check=True)


class CoreProfile(unittest.TestCase):
    def setUp(self):
        if not hasattr(self, "source"):
            self.skipTest("supply a Mocha DTB and expected endpoints")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dt = Board(Path(tmp.name) / "variant.dtb")
        shutil.copyfile(self.source, self.dt.path)

    def test_input(self):
        rows = profile(self.dt)
        self.assertEqual(target(rows, 1), self.minimum)
        self.assertEqual(target(rows, 0), self.nominal)
        self.assertEqual(target(rows, self.nominal), self.nominal)
        with self.assertRaises(ValueError):
            target(rows, self.nominal + 1)
        for level, uv in rows:
            self.assertEqual(uv, selector(max(level, self.minimum), self.nominal))
            self.assertEqual(target(rows, level), uv)

    def test_change_only_setpoints(self):
        nodes = self.dt.children(TABLE)
        for floor in (800000, 950000, 1100000):
            for node in nodes:
                level = self.dt.cell(node, "opp-level")
                uv = selector(max(floor, level), self.nominal)
                write(self.dt.path, node, "opp-microvolt", uv)
            rows = profile(self.dt)
            self.assertEqual(target(rows, 800000), floor)
            self.assertEqual(target(rows, 850000), max(floor, 850000))
            self.assertEqual(target(rows, 1100000), 1100000)
            self.assertEqual(target(rows, 1100001), self.nominal)

    def test_unknown_board(self):
        subprocess.run(["fdtput", "-t", "s", self.dt.path, "/", "compatible",
                        "vendor,unknown", "nvidia,tegra124"], check=True)
        with self.assertRaisesRegex(ValueError, "unqualified board"):
            profile(self.dt)

    def test_incompatible(self):
        first = TABLE + "/opp-800000"
        vote_850 = TABLE + "/opp-850000"
        # A selector above the floor may still be below the next OPP.
        next_uv = target(profile(self.dt), self.dt.cell(first, "opp-level") + 1)
        top = TABLE + f"/opp-{self.nominal}"
        for node, key, values in [
                (first, "opp-level", (0,)),
                (vote_850, "opp-level", (800000,)),
                (vote_850, "opp-microvolt", (840000,)),
                (first, "opp-microvolt", (next_uv + 10000,)),
                (first, "opp-microvolt", (self.minimum - 1,)),
                (vote_850, "opp-microvolt", (self.minimum,) * 3),
                (top, "opp-microvolt", (self.nominal + 10000,)),
                (SMPS7, "regulator-min-microvolt", (self.minimum + 10000,)),
                (SMPS7, "regulator-max-microvolt", (self.nominal - 10000,)),
                (SMPS7, "regulator-max-step-microvolt", (5000,)),
                (SMPS7, "regulator-settling-time-us", (0,))]:
            with self.subTest(node=node, key=key, values=values):
                shutil.copyfile(self.source, self.dt.path)
                write(self.dt.path, node, key, *values)
                with self.assertRaises(ValueError):
                    profile(self.dt)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Usage: test_core_profile.py mocha.dtb minimum-uV nominal-uV")
    CoreProfile.source = Path(sys.argv[1])
    CoreProfile.minimum, CoreProfile.nominal = map(int, sys.argv[2:])
    unittest.main(argv=sys.argv[:1], verbosity=2)
