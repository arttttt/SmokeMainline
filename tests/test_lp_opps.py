# SPDX-License-Identifier: GPL-2.0-only
"""Check Mocha's LP clock candidates and votes without enabling them on a board."""

from pathlib import Path
import sys
import unittest

if __package__:
    from .test_core_dvfs import Board, RAM_FLOOR, processes
    from .test_core_profile import TABLE, profile, target
else:
    from test_core_dvfs import Board, RAM_FLOOR, processes
    from test_core_profile import TABLE, profile, target

LP = "/opp-table-lp"
CAR = "/clock@60006000"
PLL_P, PLL_X_OUT0 = 211, 228
MHZ = 1000000

# Original Tegra12 cpu_lp limits for SoC speedo ID 0, in MHz at each mV.
MV = (800, 850, 900, 950, 1000, 1040, 1050, 1100, 1150)
LIMITS = ((312, 528, 660, 804, 912, 912, 1044, 1044, 1044),
          (312, 564, 696, 828, 960, 960, 1044, 1044, 1044))
CANDIDATES = ({312, 408, 660, 804}, {312, 408, 696, 828})


def vote(process, mhz):
    return next(mv * 1000 for mv, limit in zip(MV, LIMITS[process]) if mhz <= limit)


def supported(ram, speedo, process, revision="A01", sku=0x27, speedo_id=0, ref=12):
    """Match tegra124_core_bin and the reference used for the PLL calculation."""
    if (revision != "A01" or sku != 0x27 or speedo_id != 0 or speedo <= 0 or
            process not in (0, 1) or ram not in (0, 3) or ref != 12):
        return 0
    return 1 << process


def pllx(rate):
    """Tegra124 CCF dynamic ramp with 12 MHz PLL_REF and M = 1."""
    ref = 12 * MHZ
    minimum = (700 * MHZ + ref - 1) // ref * ref
    p = next(p for p in (1, 2, 3, 4, 5, 6, 8) if rate * p >= minimum)
    n = rate * p // ref
    return n * ref // p, n * ref


class Sources(unittest.TestCase):
    def test_pllx(self):
        for mhz in (204, 528, 564):
            for divider in (1, 2):
                _, vco = pllx(mhz * MHZ * divider)
                self.assertLess(vco, 1200 * MHZ)
        self.assertEqual(pllx(312 * MHZ), (312 * MHZ, 936 * MHZ))
        self.assertEqual(pllx(624 * MHZ), (624 * MHZ, 1248 * MHZ))
        self.assertEqual(pllx(1000 * MHZ)[0], 996 * MHZ)

    def test_pllp(self):
        # OUT4 is shared. Keep its U7.1 divider at 6 for handover.
        def divided(d):
            return 408 * MHZ * 2 // (d + 2)

        self.assertEqual(divided(6), 102 * MHZ)
        self.assertEqual(divided(2), 204 * MHZ)
        self.assertEqual(divided(1), 272 * MHZ)
        self.assertNotIn(326400000, {divided(d) for d in range(256)})
        for process in (0, 1):
            self.assertEqual(vote(process, 102), 800000)
            # Skipping pulses still exposes the CPU to 408 MHz.
            self.assertEqual(vote(process, 408), 850000)

    def test_unknown(self):
        for ram in set(range(16)) - {0, 3}:
            self.assertFalse(supported(ram, 2212, 1))
        for args in (dict(revision="A02"), dict(sku=0), dict(speedo_id=1), dict(ref=13)):
            self.assertFalse(supported(3, 2212, 1, **args))
        self.assertFalse(supported(3, 0, 0))
        for process in (-1, 2):
            self.assertFalse(supported(3, 2212, process))


class LowPower(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(cls, "tree"):
            raise unittest.SkipTest("supply a compiled Mocha DTB")
        dt = cls.tree
        cls.core = profile(dt)
        cls.rows = {}
        for node in dt.children(LP):
            high, low = dt.values(node, "opp-hz")
            props = dt.read("-p", dt.path, node)
            status = dt.read("-t", "s", dt.path, node, "status") if "status" in props else []
            cls.rows[node] = ((high << 32) | low, dt.values(node, "clocks"),
                              dt.cell(node, "opp-supported-hw"),
                              dt.cell(node, "required-opps"), status)

    def test_points(self):
        dt = self.tree
        self.assertEqual(dt.read("-t", "s", dt.path, LP, "compatible"),
                         ["operating-points-v2"])
        self.assertEqual(dt.cell("/cpu-cluster-lp", "operating-points-v2"),
                         dt.cell(LP, "phandle"))
        self.assertIn("nvidia,tegra124-car", dt.read("-t", "s", dt.path, CAR, "compatible"))
        car = dt.cell(CAR, "phandle")
        expected = set.union(*CANDIDATES)
        self.assertEqual(set(self.rows), {f"{LP}/opp-{mhz * MHZ}" for mhz in expected})
        for mhz in expected:
            rate, clocks, mask, required, status = self.rows[f"{LP}/opp-{mhz * MHZ}"]
            self.assertEqual(rate, mhz * MHZ)
            self.assertEqual(mask, sum(1 << p for p in (0, 1) if mhz in CANDIDATES[p]))
            if mhz == 408:
                self.assertEqual(clocks, [car, PLL_P])
                self.assertEqual(status, [])
            else:
                self.assertEqual(clocks, [car, PLL_X_OUT0])
                self.assertEqual(status, ["disabled"])
                actual, vco = pllx(2 * rate)
                self.assertEqual(actual, 2 * rate)
                self.assertTrue(1200 * MHZ <= vco <= 3000 * MHZ)
            for p in (0, 1):
                if mask & (1 << p):
                    level = vote(p, mhz)
                    self.assertEqual(required, dt.cell(f"{TABLE}/opp-{level}", "phandle"))
                    self.assertIn(level, dict(self.core))

    def test_profiles(self):
        levels = {self.tree.cell(f"{TABLE}/opp-{v}", "phandle"): v
                  for v in (800000, 850000, 900000, 950000)}
        floor = self.core[0][1]
        for ram in (0, 3):
            for speedo in (1, 2060, 2061, 2100, 2101, 2212):
                legacy, linux = processes(speedo)
                hw = supported(ram, speedo, linux)
                selected = [(hz // MHZ, levels[link], status)
                            for hz, _, mask, link, status in self.rows.values() if hw & mask]
                self.assertEqual({mhz for mhz, _, s in selected if not s}, {408})
                self.assertEqual({mhz for mhz, _, _ in selected}, CANDIDATES[linux])
                for mhz, level, _ in selected:
                    self.assertGreaterEqual(level, vote(legacy, mhz))
                    for other in set(RAM_FLOOR.values()) | set(dict(self.core)) | {0}:
                        self.assertEqual(target(self.core, max(level, other)),
                                         max(floor, level, other))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_lp_opps.py tegra124-xiaomi-mocha.dtb")
    LowPower.tree = Board(Path(sys.argv.pop()))
    unittest.main(verbosity=2)
