# SPDX-License-Identifier: GPL-2.0-only
"""Run the applied EMC, LP and SE control paths with failing clock and PM calls."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def function(source, name):
    start = re.search(r"^(?:static )?(?:int|void|bool) " + name + r"\(", source, re.M).start()
    return source[start:source.index("\n}", start) + 2] + "\n"


COMMON = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <setjmp.h>
#include <stddef.h>

struct device { void *pm_domain; };
static struct device client;
static int held, failed_vote, suspended, requests;
static bool on_lp, ready = true;
#define tegra124_pmc_core_ready() ready
static int clocks;

#define pm_runtime_suspended(dev) suspended
static int dev_pm_genpd_set_performance_state(struct device *dev, int level)
{
    assert(dev == &client && !on_lp && !clocks && !suspended);
    requests++;
    if (failed_vote == requests)
        return -EIO;
    held = level;
    return 0;
}
"""


class CoreConsumers(unittest.TestCase):
    def setUp(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")

    def exercise(self, source, common=COMMON):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "exercise"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-x", "c",
                            "-", "-o", binary], input=common + source,
                           text=True, check=True)
            subprocess.run([binary], check=True)

    def test_core_watch(self):
        pmc = (self.kernel / "drivers/soc/tegra/pmc.c").read_text()
        watch = function(pmc, "tegra124_core_watch")
        start = watch.index('for_each_node_with_property(node, "required-opps")')
        end = watch.index("err = devm_delayed_work_autocancel", start)
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
struct device_node {
    struct device_node *parent;
    const char *compatible;
    int frequencies;
    bool domains, disabled;
};
static struct device_node core, level = { .parent = &core };
static struct device_node table_node = { .compatible = "operating-points-v2" };
static struct device_node row = { &table_node, NULL, 1 };
#define __free(name)
#define for_each_node_with_property(n, prop) for (n = &row; n; n = NULL)
#define of_parse_phandle(...) (&level)
#define of_device_is_available(n) (!(n)->disabled)
#define of_device_is_compatible(n, s) ((n)->compatible && !strcmp((n)->compatible, s))
#define of_property_present(n, s) (!strcmp(s, "compatible") ? !!(n)->compatible : (n)->domains)
#define of_property_count_u64_elems(n, s) ((n)->frequencies)
#define tegra124_powergate_has_opp(...) false
#define of_node_name_eq(...) false
#define tegra124_core_add_client(...) 0
#define of_node_put(n) ((void)0)

static int pending(void)
{
    struct device_node *node, *table = &core;
    struct { struct { int boot_pending; } supply; } domain = {{1}}, *pd = &domain;
    struct { struct device_node *of_node; } *dev = NULL;
    int err;
""" + watch[start:end] + r"""
    return pd->supply.boot_pending;
}

int main(void)
{
    assert(pending() == 1);
    row.compatible = "vendor,unknown";
    assert(pending() == 2);
    row.compatible = NULL;
    row.domains = true;
    assert(pending() == 2);
    row.domains = false;
    row.frequencies = -1;
    assert(pending() == 2);
    row.frequencies = 1;
    table_node.compatible = "vendor,unknown";
    assert(pending() == 2);
    row.disabled = true;
    assert(pending() == 1);
}
"""
        self.exercise(source, common="")

    def test_emc_boot(self):
        emc = (self.kernel / "drivers/memory/tegra/tegra124-emc.c").read_text()
        self.exercise(r"""
#include <limits.h>
struct timing { unsigned long rate; };
struct tegra_emc {
    struct device *dev;
    struct timing timings[2], last_timing;
    unsigned long core_uv;
    int num_timings, reqs;
};
static unsigned long route;
static int locked;
#define tegra124_clk_emc_matches(clk, rate, parent) (route == (rate))
#define emc_wait_ready(emc, timing) (!ready)
#define mutex_lock(lock) (locked++)
#define mutex_unlock(lock) (locked--)
#define trace_tegra124_emc_floor(...) ((void)0)
#define dev_warn(...) ((void)0)
static int tegra124_emc_request(int *reqs, unsigned long min, unsigned long max)
{
    assert(locked && !min && max == ULONG_MAX);
    return dev_pm_genpd_set_performance_state(&client, 1010000);
}
""" + function(emc, "tegra124_emc_set_floor") + function(emc, "tegra124_emc_boot_vote") + r"""
int main(void)
{
    struct tegra_emc emc = { &client, {{204000000}, {924000000}}, {0}, 0, 2 };
    route = 700000000;
    held = 1010000;
    assert(!tegra124_emc_boot_vote(&emc) && !held && !emc.last_timing.rate);
    route = 924000000;
    ready = false;
    assert(!tegra124_emc_boot_vote(&emc) && !held && !emc.last_timing.rate);
    failed_vote = requests + 1;
    assert(tegra124_emc_boot_vote(&emc) == -EIO && !emc.last_timing.rate);
    ready = true;
    assert(!tegra124_emc_boot_vote(&emc) && held == 1010000);
    assert(emc.last_timing.rate == route && !locked);
}
""")

    def test_lp(self):
        lp = (self.kernel / "arch/arm/mach-tegra/cluster-tegra124.c").read_text()
        withdrawn = lp[lp.index("#define LP_WITHDRAWN"):lp.index("static unsigned int lp_mode")]
        self.exercise(withdrawn + r"""
static struct { int level, uv; } lp_point = { 850000, 950000 };
static int confirm_error;
static int tegra124_pmc_core_confirm(int uv)
{
    assert(held == 850000 && uv == 950000);
    return confirm_error;
}
static struct device *lp_core = &client;
static jmp_buf fatal;
static int stop, entry, back, attempts, trips, power_error;
static int other = 800000; /* EMC 68 MHz */
#define pr_err(...) ((void)0)
#define lp_stop_reason() (stop ? LP_WITHDRAWN : 0)
#define lp_dfll_stop() 0
#define lp_dog(ms) ((void)0)
#define lp_sensors_on() ((void)0)
typedef int ktime_t;
static ktime_t now;
#define ktime_get() now
#define ktime_before(t,d) ((t)<(d))
#define tegra124_soctherm_cpu_off(d) ((*(d) = 250), 0)
#define hrtimer_cancel(timer) ((void)0)
#define usleep_range(lo, hi) ((void)0)
#define lp_fatal(msg, err) longjmp(fatal, 1)
static int tegra124_switch_cluster(bool lp)
{
    assert(held == 850000 && lp != on_lp);
    if (lp && entry) {
        stop = 1;
        return entry;
    }
    if (!lp && back && attempts++ < 2)
        return back;
    on_lp = lp;
    return 0;
}

static int lp_power_off(ktime_t deadline)
{
    assert(now < deadline);
    assert(on_lp && held == 850000);
    other = 1150000; /* storage opens, then closes before G is back */
    assert(held < other);
    other = 800000;
    assert(held > other);
    return power_error;
}
""" + function(lp, "lp_switch") + function(lp, "lp_run") + r"""
static int lp_with_clocks(void)
{
    assert(held == 850000);
    trips++;
    return lp_run();
}
""" + function(lp, "lp_retry") + function(lp, "lp_unwind") + function(lp, "lp_with_core") + r"""
int main(void)
{
    ready = false;
    assert(lp_with_core() == -EAGAIN && !requests);
    ready = true;
    suspended = 1;
    assert(lp_with_core() == -EAGAIN && !requests);
    suspended = 0;
    failed_vote = 1;
    assert(lp_with_core() == -EIO && !trips && !held);
    confirm_error = -ERANGE;
    assert(lp_with_core() == -ERANGE && !trips && !held);
    confirm_error = 0;
    stop = 1;
    assert(lp_with_core() == LP_WITHDRAWN && !trips && !held);
    stop = 0;
    entry = -EAGAIN;
    assert(lp_with_core() == LP_WITHDRAWN && !on_lp && !held);
    failed_vote = requests + 2;
    assert(lp_with_core() == -EIO && held == 850000);
    stop = entry = 0;
    back = -EAGAIN;
    assert(!lp_with_core() && attempts == 3 && !held);
    now = 250;
    assert(lp_with_core() == -ETIMEDOUT && !held && !on_lp);
    now = 0;
    power_error = -EIO;
    assert(lp_with_core() == -EIO && !on_lp && !held);
    power_error = 0;
    failed_vote = requests + 2;
    assert(lp_with_core() == -EIO && !on_lp && held == 850000);
    assert(!lp_with_core() && !held);
    back = -EIO;
    attempts = 0;
    if (!setjmp(fatal)) {
        lp_with_core();
        assert(false);
    }
    assert(on_lp && held == 850000);
}
""")

    def test_se(self):
        se = (self.kernel / "drivers/soc/tegra/tegra124-se.c").read_text()
        pmc = (self.kernel / "drivers/soc/tegra/pmc.c").read_text()
        functions = ("tegra_se_core", "tegra_se_detach_core", "tegra_se_init_core",
                     "tegra_se_release_core", "tegra_se_enable",
                     "tegra_se_disable", "tegra_se_suspend", "tegra_se_resume")
        self.exercise(r"""
typedef unsigned int u32;
struct tegra_se {
    struct device *dev;
    int clk, entropy;
    unsigned int core_state;
    bool busy, saved, failed;
};
static struct tegra_se engine = { &client, 1, 2 };
#include <limits.h>
#include <stdint.h>
static int fail_clock, fail_reset, dma_error, attach_err, nominal, count;
struct device_node { int level; };
struct generic_pm_domain { int domain; };
struct tegra_pmc_core_pd { struct generic_pm_domain genpd; };
static struct tegra_pmc_core_pd core;
static struct device_node top_node, low_node = { 850000 }, *link;
#define __free(name)
#define IS_ERR(ptr) ((intptr_t)(ptr) < 0)
#define PTR_ERR(ptr) ((intptr_t)(ptr))
#define tegra124_pmc_core_domain() (attach_err ? (void *)(intptr_t)attach_err : &core)
static struct dev_pm_opp *mock_top(unsigned int *level)
{
    *level = nominal;
    return (struct dev_pm_opp *)&top_node;
}
#define dev_pm_opp_find_level_floor(dev, level) mock_top(level)
#define dev_pm_opp_get_of_node(opp) ((struct device_node *)(opp))
#define dev_pm_opp_get_voltage(opp) top_node.level
#define dev_pm_opp_put(opp) ((void)0)
#define of_parse_phandle(node, prop, idx) link
#define of_property_count_u32_elems(node, prop) count
#define of_property_present(node, prop) (count != 0)
#define pm_genpd_remove_device(data) (((struct device *)data)->pm_domain = NULL)
static int pm_genpd_add_device(struct generic_pm_domain *pd, struct device *dev)
{
    assert(!dev->pm_domain);
    dev->pm_domain = &pd->domain;
    return 0;
}
""" + function(pmc, "tegra124_pmc_core_nominal") + function(pmc, "tegra124_pmc_core_attach") + r"""
static int devm_add_action_or_reset(struct device *dev, void (*fn)(void *), void *data)
{
    assert(dev == data && fn && dev->pm_domain);
    return 0;
}
#define dev_get_drvdata(dev) (&engine)
#define pm_suspend_target_state 1
#define PM_SUSPEND_MEM 1
#define tegra_pmc_get_suspend_mode() 1
#define TEGRA_SUSPEND_LP0 1
#define clk_set_rate(clk, rate) 0
#define reset_control_deassert(rst) fail_reset
#define reset_control_assert(rst) 0
#define readl(addr) (clocks += 0)
#define writel(value, addr) ((void)(value))
#define SE_RO_ENABLE 0
#define SE_RO_LOCK 0
#define udelay(us) ((void)0)
#define dev_warn(...) ((void)0)
#define dev_err(...) ((void)0)
#define dev_dbg(...) ((void)0)
#define tegra124_lp0_check_se_dma() 0
#define tegra_se_generate(se) dma_error
#define tegra_se_save_image(se) 0
#define tegra124_pmc_set_se_context(addr) 0
#define tegra124_pmc_clear_se_context() 0
#define tegra_se_seal(...) 0
#define memzero_explicit(ptr, size) ((void)0)
static int clk_prepare_enable(int clk)
{
    assert(held == nominal && clocks == clk - 1);
    if (clk == fail_clock)
        return -EIO;
    clocks++;
    return 0;
}
static void clk_disable_unprepare(int clk)
{
    assert(held == nominal && clocks == clk);
    clocks--;
}
""" + "".join(function(se, name) for name in functions) + r"""
int main(void)
{
    nominal = top_node.level = 1140000; /* Different DT nominal level. */
    client.pm_domain = &core.genpd.domain;
    assert(tegra_se_init_core(&engine) == -EINVAL);
    count = 1;
    link = &low_node;
    assert(tegra_se_init_core(&engine) == -EINVAL);
    link = &top_node;
    client.pm_domain = &engine;
    assert(tegra_se_init_core(&engine) == -EINVAL);
    client.pm_domain = &core.genpd.domain;
    count = 2;
    assert(tegra_se_init_core(&engine) == -EINVAL);
    count = 1;
    top_node.level = 1150000;
    assert(tegra_se_init_core(&engine) == -EINVAL && !requests && !clocks);
    held = top_node.level = nominal;
    assert(!tegra_se_init_core(&engine) && !held);
    failed_vote = requests + 1;
    assert(tegra_se_suspend(&client) == -EIO && !held && !clocks);
    for (fail_clock = 1; fail_clock <= 2; fail_clock++)
        assert(tegra_se_suspend(&client) == -EIO && !held && !clocks);
    fail_reset = -EIO;
    assert(tegra_se_suspend(&client) == -EIO && !held && !clocks);
    fail_reset = 0;
    assert(!tegra_se_suspend(&client) && !held && !clocks && engine.saved);
    assert(!tegra_se_resume(&client) && !held && !clocks && !engine.saved);
    assert(!tegra_se_suspend(&client));
    failed_vote = requests + 1;
    assert(tegra_se_resume(&client) == -EIO && !held && !clocks && engine.failed);
    engine.failed = false;
    dma_error = -EIO;
    assert(tegra_se_suspend(&client) == -EIO && !held && !clocks);
    client.pm_domain = NULL;
    assert(tegra_se_init_core(&engine) == -EINVAL);
    count = 0;
    link = NULL;
    attach_err = -ENODEV;
    assert(!tegra_se_init_core(&engine) && !client.pm_domain);
    attach_err = -EAGAIN;
    assert(tegra_se_init_core(&engine) == -EAGAIN);
    attach_err = 0;
    nominal = top_node.level = 1150000;
    assert(!tegra_se_init_core(&engine) && client.pm_domain);
    ready = false;
    assert(tegra_se_suspend(&client) == -EAGAIN && !held && !clocks);
    ready = true;
    engine.busy = true;
    assert(tegra_se_suspend(&client) == -EIO && held == nominal && clocks == 2);
    assert(!tegra_se_resume(&client) && held == nominal && clocks == 2);
}
""")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_core_consumers.py path-to-applied-linux")
    CoreConsumers.kernel = Path(sys.argv.pop())
    unittest.main(verbosity=2)
