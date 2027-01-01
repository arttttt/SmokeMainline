# SPDX-License-Identifier: GPL-2.0-only
"""Check Mocha CORE votes against the final DTB, including both RAM codes."""

from pathlib import Path
import subprocess
import sys
import unittest

PMC = "/pmc@7000e400"
CORE = PMC + "/core-domain"
SMPS7 = "/i2c@7000d000/pmic@58/pmic/regulators/smps7"
EMC = "/external-memory-controller@7001b000"
NOMINAL = 1150000
FLOOR = 950000
# R24.1 board-ardbeg-memory.c, normal and derated Mocha 2 GiB tables.
# Use frequency keys. Never index the original voltage ladder by a new row.
RAM_FLOOR = dict.fromkeys((12750000, 20400000, 40800000, 68000000,
                           102000000, 204000000), 800000)
RAM_FLOOR.update({300000000: 820000, 396000000: 850000, 528000000: 880000,
                  600000000: 910000, 792000000: 980000, 924000000: 1010000})


def selector(minimum, maximum):
    """SMPS7 RANGE=0, rising segment. Never round an upper cap up."""
    first = (minimum + 9999) // 10000
    last = maximum // 10000
    if not 50 <= first <= min(last, 165):
        raise ValueError("unrepresentable voltage interval")
    return first * 10000


def curve(levels, rates):
    if (len(rates) != len(levels) or not levels or
            any(a >= b for a, b in zip(levels, levels[1:])) or
            any(a > b for a, b in zip(rates, rates[1:]))):
        raise ValueError("misaligned or non-monotonic operating points")
    return dict(zip(levels, rates))


def processes(speedo):
    # NVIDIA tegra12_speedo.c versus Linux speedo-tegra124.c for SKU 0x27.
    return int(speedo >= 2061), int(speedo >= 2101)


class Limits(unittest.TestCase):
    def test_selectors(self):
        self.assertEqual(selector(1125000, NOMINAL), 1130000)
        self.assertEqual(selector(1100000, 1125000), 1100000)
        for upper in (1125000, 1129999):
            with self.assertRaises(ValueError):
                selector(1125000, upper)

    def test_speedo_boundary(self):
        self.assertEqual(processes(2060), (0, 0))
        for value in (2061, 2100):
            self.assertEqual(processes(value), (1, 0))
        for value in (2101, 2212):
            self.assertEqual(processes(value), (1, 1))

    def test_reject_bad_profiles(self):
        for rates in ([480, 468, 528], [120, 112, 120], [480, 528]):
            with self.assertRaises(ValueError):
                curve([1100, 1125, 1150], rates)


class Board:
    def __init__(self, path):
        self.path = path

    def read(self, *args):
        return subprocess.check_output(["fdtget", *args], text=True).split()

    def children(self, node):
        return [node + "/" + n for n in self.read("-l", self.path, node)]

    def values(self, node, key):
        return list(map(int, self.read("-t", "u", self.path, node, key)))

    def cell(self, node, key):
        value, = self.values(node, key)
        return value


class CompiledTree(unittest.TestCase):
    def setUp(self):
        if not hasattr(self, "tree"):
            self.skipTest("run test_core_dvfs.py with a compiled Mocha DTB")
        self.assertIn("xiaomi,mocha", self.tree.read("-t", "s", self.tree.path,
                                                    "/", "compatible"))

    def test_core(self):
        dt = self.tree
        self.assertEqual(dt.cell(PMC, "core-supply"), dt.cell(SMPS7, "phandle"))
        self.assertEqual(dt.cell(SMPS7, "ti,roof-floor"), 3)
        self.assertNotIn("ti,smps-range", dt.read("-p", dt.path, SMPS7))
        self.assertEqual(dt.cell(SMPS7, "regulator-max-step-microvolt"), 10000)
        self.assertEqual(dt.cell(CORE, "operating-points-v2"),
                         dt.cell("/opp-table-core", "phandle"))
        levels = {}
        for node in dt.children("/opp-table-core"):
            level = dt.cell(node, "opp-level")
            self.assertEqual(node, f"/opp-table-core/opp-{level}")
            target = dt.cell(node, "opp-microvolt")
            self.assertNotIn(level, levels)
            self.assertGreaterEqual(target, level)
            self.assertEqual(selector(target, target), target)
            levels[level] = target
        expected = set(RAM_FLOOR.values()) | {900000, 950000, 1000000, 1100000, NOMINAL}
        self.assertEqual(levels, {level: max(level, FLOOR) for level in expected})
        self.assertEqual(dt.cell("/crypto@70012000", "power-domains"),
                         dt.cell(CORE, "phandle"))
        self.assertEqual(dt.cell("/crypto@70012000", "required-opps"),
                         dt.cell("/opp-table-core/opp-1150000", "phandle"))
        rtc = SMPS7.rsplit("/", 1)[0] + "/ldo8"
        for key in ("regulator-min-microvolt", "regulator-max-microvolt"):
            self.assertEqual(dt.cell(rtc, key), 950000)
        self.assertEqual(dt.cell(CORE, "nvidia,voltage-hold-ms"), 30)
        self.assertEqual(dt.cell(SMPS7, "regulator-settling-time-us"), 1000)
        for key in ("regulator-settling-time-up-us", "regulator-settling-time-down-us",
                    "regulator-ramp-delay"):
            self.assertNotIn(key, dt.read("-p", dt.path, SMPS7))
        self.assertLessEqual(dt.cell(SMPS7, "regulator-min-microvolt"), min(levels.values()))
        self.assertGreaterEqual(dt.cell(SMPS7, "regulator-max-microvolt"), NOMINAL)

    def test_partition_and_storage_votes(self):
        dt = self.tree
        nominal = dt.cell("/opp-table-core/opp-1150000", "phandle")
        self.assertEqual(dt.cell("/opp-table-core/opp-1150000", "opp-level"), NOMINAL)
        root = dt.cell(CORE, "phandle")
        gates = PMC + "/powergates/"
        sor = dt.cell(gates + "sor", "phandle")
        for gate in ("dis", "disb", "sor", "vic"):
            self.assertEqual(dt.cell(gates + gate, "required-opps"), nominal)
            parent = sor if gate in ("dis", "disb") else root
            self.assertEqual(dt.cell(gates + gate, "power-domains"), parent)
        wlan, emmc = "/mmc@700b0000", "/mmc@700b0600"
        mid = dt.cell("/opp-table-core/opp-1100000", "phandle")
        for host in (wlan, "/mmc@700b0400", emmc):
            self.assertEqual(dt.cell(host, "power-domains"), root)
            self.assertEqual(dt.cell(host, "required-opps"), mid if host == wlan else nominal)
        # Platform clock defaults precede the required performance state.
        car = "/clock@60006000"
        provider = dt.cell(car, "phandle")
        # clk-conf prefers the 64-bit property over assigned-clock-rates.
        for node in (car, wlan, emmc):
            self.assertNotIn("assigned-clock-rates-u64", dt.read("-p", dt.path, node))
        # CAR sets the divider first. The host then selects PLL_P.
        for node in (car, wlan):
            self.assertEqual(dt.values(node, "assigned-clocks"), [provider, 14])
        self.assertEqual(dt.cell(car, "assigned-clock-rates"), 2400000)
        self.assertEqual(dt.values(car, "assigned-clock-parents"), [provider, 201])
        self.assertEqual(dt.values(wlan, "assigned-clock-parents"), [provider, 211])
        self.assertEqual(dt.cell(wlan, "assigned-clock-rates"), 81600000)
        self.assertEqual(dt.values(emmc, "assigned-clocks"), [provider, 15])
        self.assertEqual(dt.cell(emmc, "assigned-clock-rates"), 51000000)
        self.assertNotIn("assigned-clock-parents", dt.read("-p", dt.path, emmc))
        self.assertEqual(dt.cell("/mmc@700b0000", "max-frequency"), 82000000)
        self.assertNotIn("max-frequency", dt.read("-p", dt.path, "/mmc@700b0400"))
        self.assertEqual(dt.cell("/mmc@700b0600", "max-frequency"), 200000000)
        self.assertEqual(dt.cell(emmc, "nvidia,default-trim"), 4)
        self.assertEqual(dt.cell(emmc, "nvidia,ddr52-trim"), 0)

    def test_video_powergates(self):
        dt = self.tree
        car = dt.cell("/clock@60006000", "phandle")
        gates = PMC + "/powergates/"
        nominal = dt.cell("/opp-table-core/opp-1150000", "phandle")
        for gate, clocks in (("venc", [23, 3, 196, 52]), ("vic", [178])):
            # ISP, ISPB, VI, CSI on VENC and VIC03 on VIC.
            self.assertEqual(dt.values(gates + gate, "clocks"),
                             [cell for clock in clocks for cell in (car, clock)])
            self.assertEqual(dt.cell(gates + gate, "required-opps"), nominal)
        self.assertEqual(dt.cell(gates + "venc", "power-domains"),
                         dt.cell(gates + "dis", "phandle"))

    def test_vic_dividers_and_votes(self):
        dt = self.tree
        vic = "/host1x@50000000/vic@54340000"
        table = "/opp-table-vic"
        maps = "/thermal-zones/tmp451-skin-thermal/cooling-maps"
        self.assertEqual(dt.cell(vic, "operating-points-v2"), dt.cell(table, "phandle"))
        self.assertEqual(dt.cell(vic, "required-opps"),
                         dt.cell("/opp-table-core/opp-850000", "phandle"))
        self.assertEqual(dt.cell(vic, "power-domains"),
                         dt.cell(PMC + "/powergates/vic", "phandle"))
        self.assertEqual(dt.values(maps + "/map-vic", "cooling-device"),
                         [dt.cell(vic, "phandle"), 1, 1])
        self.assertEqual(dt.cell(maps + "/map-vic", "trip"),
                         dt.cell(maps + "/map-host1x", "trip"))
        # INT8 uses only whole divisors. No PLL change is needed on Mocha.
        rates = sorted(dt.values(node, "opp-hz") for node in dt.children(table))
        self.assertEqual(rates, [[0, 150000000], [0, 300000000]])

    def test_cold_floor(self):
        dt = self.tree
        opp = "/opp-table-core/opp-950000"
        zone = "/thermal-zones/tmp451-cpu-thermal"
        sensor = "/i2c@7000c000/temperature-sensor@4c"
        self.assertEqual(dt.cell(CORE, "nvidia,cold-opp"), dt.cell(opp, "phandle"))
        self.assertEqual(dt.cell(opp, "opp-level"), 950000)
        self.assertEqual(dt.cell(opp, "opp-microvolt"), max(FLOOR, 950000))
        self.assertEqual(dt.cell(CORE, "nvidia,cold-thermal-zone"), dt.cell(zone, "phandle"))
        self.assertEqual(dt.values(zone, "thermal-sensors"), [dt.cell(sensor, "phandle"), 1])
        self.assertIn("ti,tmp451", dt.read("-t", "s", dt.path, sensor, "compatible"))
        self.assertEqual(dt.cell(CORE, "nvidia,cold-threshold-millicelsius"), 20000)
        self.assertEqual(dt.cell(CORE, "nvidia,cold-hysteresis-millicelsius"), 1000)

    def test_sdio_divider(self):
        # T124 CAR U7.1, rounded toward the slower clock. Stage CLK_M
        # first, independent of the rate reported by the boot PLL.
        def divider(rate, target):
            return min(255, max(0, (2 * rate + target - 1) // target - 2))

        def output(rate, div):
            return (2 * rate + div + 1) // (div + 2)

        dt = self.tree
        target = dt.cell("/clock@60006000", "assigned-clock-rates")
        pll = 408000000
        div = divider(12000000, target)
        self.assertEqual(div, 8)
        self.assertEqual(output(pll, div), 81600000)
        self.assertEqual(output(pll, divider(pll, 82000000)), 81600000)
        self.assertEqual(output(pll, divider(pll, 136000000)), 136000000)
        self.assertLess(output(pll, divider(pll, 135999999)), 136000000)
        self.assertGreater(output(pll, divider(pll, 163200000)), 136000000)
        self.assertEqual(output(pll, divider(1000000, target)), pll)
        # Include the 136 MHz CCF limit, DDR50 and DDR52 host clocks.
        for request in (400000, 82000000, 100000000, 104000000,
                        136000000, 204000000, 408000000):
            rounded = output(pll, divider(pll, min(request, 136000000)))
            self.assertLessEqual(rounded, 136000000)
            self.assertEqual(output(pll, divider(pll, rounded)), rounded)

    def test_emc(self):
        dt = self.tree
        self.assertEqual(dt.cell(EMC, "power-domains"), dt.cell(CORE, "phandle"))
        self.assertEqual(dt.cell(EMC, "operating-points-v2"),
                         dt.cell("/opp-table-emc", "phandle"))
        # Select the actual T124 SoC speedo ID 0 profile, including shared rows.
        active = {}
        for node in dt.children("/opp-table-emc"):
            mask = dt.cell(node, "opp-supported-hw")
            if not mask & 1:
                continue
            high, rate = dt.values(node, "opp-hz")
            self.assertEqual(high, 0)
            self.assertNotIn(rate, active)
            target, low, high = dt.values(node, "opp-microvolt")
            self.assertLessEqual(low, target)
            self.assertLessEqual(selector(target, high), NOMINAL)
            if rate in RAM_FLOOR and rate >= 300000000:
                self.assertEqual(mask, 1)
            active[rate] = target
        rates = sorted(active)
        curve(rates, [active[r] for r in rates])
        for owner in ("/clock@60006000", "/memory-controller@70019000", EMC):
            profiles = set()
            for group in dt.children(owner):
                if not group.split("/")[-1].startswith("emc-timings-"):
                    continue
                code = dt.cell(group, "nvidia,ram-code")
                self.assertNotIn(code, profiles)
                profiles.add(code)
                clocks = [dt.cell(t, "clock-frequency") for t in dt.children(group)]
                self.assertCountEqual(clocks, RAM_FLOOR.keys(), (group, code))
                for rate in clocks:
                    self.assertEqual(active[rate], RAM_FLOOR[rate], (group, rate))
            self.assertEqual(profiles, {0, 3}, owner)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        FLOOR = int(sys.argv.pop())
    if len(sys.argv) != 2:
        sys.exit("Usage: test_core_dvfs.py tegra124-xiaomi-mocha.dtb [floor-uV]")
    CompiledTree.tree = Board(Path(sys.argv.pop()))
    unittest.main(verbosity=2)
