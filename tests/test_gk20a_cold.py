# SPDX-License-Identifier: GPL-2.0-only
"""Replay Mocha GPU voltage and sensor transitions from the applied kernel."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def section(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start)]


class ColdVoltage(unittest.TestCase):
    def test_supply(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        nouveau = self.kernel / "drivers/gpu/drm/nouveau"
        tegra = (nouveau / "include/nvkm/core/tegra.h").read_text()
        volt = (nouveau / "nvkm/subdev/volt/gk20a.c").read_text()
        header = (nouveau / "nvkm/subdev/volt/gk20a.h").read_text()
        clk = (nouveau / "nvkm/subdev/clk/base.c").read_text()
        transition = section(clk, "static int\nnvkm_cstate_prog(", "static void\nnvkm_cstate_del(")
        pm = (nouveau / "nouveau_platform.c").read_text()
        therm = (self.kernel / "drivers/thermal/tegra/soctherm.c").read_text()
        macros = re.findall(r"^#define (?:READBACK_|SENSOR_(?:CONFIG[01]|STATUS[01]|"
                            r"TEMP_SW_OVERRIDE)|REG_GET_MASK).*", therm, re.M)
        source = "\n".join((
            MOCKS, *macros,
            section(therm, "static int translate_temp(", "\n}") + "\n}",
            section(therm, "static bool soctherm_sensor_read(", "EXPORT_SYMBOL_GPL("),
            section(tegra, "struct gk20a_cold {", "struct nvkm_device_tegra {"),
            SUPPLY,
            section(header, "struct cvb_coef {", "struct gk20a_volt {"),
            section(volt, "static const struct cvb_coef", "static int\ngk20a_volt_vid_get"),
            section(pm, "static int nouveau_platform_suspend_dvfs(",
                    "static int nouveau_platform_restore("),
            LIFECYCLE,
            section(therm, "soctherm_debug_init(pdev);", "static void tegra_soctherm_remove"),
            section(therm, "static void tegra_soctherm_remove(", "static void soctherm_resume_irqs"),
            section(pm, "static void nouveau_platform_shutdown(", "struct platform_driver nouveau"),
            CLOCK, section(transition, "if (volt) {", "if (therm) {"), "return ret; }",
            TEST,
        ))
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "cold"
            for provider in (0, 1):
                with self.subTest(soctherm=provider):
                    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror",
                                    f"-DCONFIG_TEGRA_SOCTHERM={provider}",
                                    "-x", "c", "-", "-o", binary],
                                   input=source, text=True, check=True)
                    subprocess.run([binary], check=True)


MOCKS = r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <strings.h>

typedef uint32_t u32;
typedef uint16_t u16;
#define __iomem
#define BIT(n) (1U << (n))
#define max(a,b) ((a) > (b) ? (a) : (b))
#define DIV_ROUND_UP(n,d) (((n) + (d) - 1) / (d))
#define DIV_ROUND_CLOSEST(n,d) (((n) + ((n) < 0 ? -(d) : (d)) / 2) / (d))
#define IS_REACHABLE(x) (x)
#define msecs_to_jiffies(ms) (ms)
#define time_after_eq(a,b) ((long)((a) - (b)) >= 0)
#define dev_err_ratelimited(...) ((void)0)

struct mutex { bool held; };
static struct mutex gpu_sample_lock;
static struct mutex *take(struct mutex *lock)
{
    assert(!lock->held);
    lock->held = true;
    return lock;
}
static void release(struct mutex **lock) { (*lock)->held = false; }
#define mutex_init(m) ((m)->held = false)
#define guard(type) struct mutex *held __attribute__((cleanup(release))) = take
#define scoped_guard(type,m) for (int once = 0; !once; ) for (guard(type)(m); !once++; )
#define scoped_cond_guard(type,fail,m) if ((m)->held) { fail; } else scoped_guard(type,m)
#define lockdep_assert_held(m) assert((m)->held)

enum { TEGRA124_SOCTHERM_SENSOR_GPU = 2 };
struct tegra_tsensor_group { int id, sensor_temp_offset; u32 sensor_temp_mask; };
struct tegra_tsensor { struct tegra_tsensor_group *group; int base; };
struct soc {
    unsigned num_tsensors;
    struct tegra_tsensor *tsensors;
    bool set_cpu_therm_control;
    void (*set_cpu_therm_pending)(bool);
};
struct tegra_soctherm {
    void *regs;
    struct soc *soc;
    struct mutex thermctl_lock;
    bool tsensors_pending, inaccessible;
};
static struct tegra_soctherm *lp_soctherm, *gpu_soctherm;
#define soctherm_accessible(ts) (!(ts)->inaccessible)
#define readl(p) (*(u32 *)(p))

struct work_struct { void (*fn)(struct work_struct *); };
struct delayed_work { struct work_struct work; bool queued, disabled; };
static unsigned long jiffies;
#define INIT_DELAYED_WORK(w,f) ((w)->work.fn = (f))
#define schedule_delayed_work(w,d) ((w)->queued = !(w)->disabled)
#define disable_delayed_work_sync(w) do { (w)->disabled = true; (w)->queued = false; } while (0)
#define cancel_delayed_work_sync(w) ((w)->queued = false)
#define to_delayed_work(w) ((struct delayed_work *)(w))
#define container_of(p,t,m) ((t *)((char *)(p) - offsetof(t,m)))
"""


SUPPLY = r"""
struct regulator { int uv, vote, error, read_error, syncs; };
struct nvkm_device_tegra { struct gk20a_cold cold; struct regulator *vdd; };
struct device { struct nvkm_device_tegra *gpu; bool stopped; int error; };
#define nouveau_platform_tegra(dev) ((dev)->gpu)
static int gk20a_devfreq_suspend(struct device *d)
{
    d->stopped = !d->error;
    return d->error;
}
static int gk20a_devfreq_resume(struct device *d) { d->stopped = false; return 0; }
static int regulator_get_voltage(struct regulator *r) { return r->read_error ?: r->uv; }
static int regulator_set_voltage(struct regulator *r, int uv, int limit)
{
    assert(!gpu_sample_lock.held && uv <= limit);
    if (r->error)
        return r->error;
    if (uv != r->vote)
        r->uv = r->vote = uv;
    return 0;
}
static int regulator_sync_voltage(struct regulator *r)
{
    r->syncs++;
    r->uv = r->vote;
    return 0;
}
"""


LIFECYCLE = r"""
struct platform_device {
    struct device dev;
    struct tegra_soctherm *sensor;
    bool tegra124;
};
static int pm_result;
static bool runtime_called;
static int pm_runtime_get_sync(struct device *d)
{
    runtime_called = true;
    if (pm_result == 0)
        assert(!nouveau_platform_resume_dvfs(d));
    return pm_result;
}
static void gk20a_devfreq_stop(struct device *d)
{
    struct delayed_work *poll = &d->gpu->cold.poll;
    assert(runtime_called && poll->disabled && !poll->queued);
    d->stopped = true;
}

#define platform_get_drvdata(p) ((p)->sensor)
#define debugfs_remove_recursive(dir) ((void)0)
#define soctherm_debug_init(p) ((void)0)
#define of_device_is_compatible(node,compat) (pdev->tegra124)
#define smp_store_release(p,v) (*(p) = (v))
#define TEGRA124_NUM_TSENSORS 8
#define WARN_ON(cond) (cond)
static int publish(struct platform_device *pdev)
{
    struct tegra_soctherm *tegra = pdev->sensor;
    struct soc *soc = tegra->soc;
"""


CLOCK = r"""
struct clock {
    struct clock *func;
    int (*calc)(struct clock *, void *);
    int (*prog)(struct clock *);
    void (*tidy)(struct clock *);
    int error;
};
static int calculate(struct clock *clk, void *target) { return 0; }
static int program(struct clock *clk) { return clk->error; }
static void tidy(struct clock *clk) { }
#define nvkm_error(...) ((void)0)
#define nvkm_volt_set_id(v, u, min, temp, cond) gk20a_volt_request(v->gpu, u, cond)
static int transition(struct nvkm_device_tegra *gpu, int uv, int error)
{
    struct clock state = { &state, calculate, program, tidy, error }, *clk = &state;
    struct { bool keep_on_error; struct nvkm_device_tegra *gpu; } vote = { true, gpu };
    typeof(vote) *volt = &vote;
    struct { int voltage; } target = { uv }, *cstate = &target;
    int ret;
"""


TEST = r"""
static u32 regs[128];
static struct regulator rail = { .uv = 710000 };
static struct nvkm_device_tegra gpu = { .vdd = &rail };
static struct device dev = { .gpu = &gpu };

static void poll(int degrees, int code)
{
    struct delayed_work *w = &gpu.cold.poll;
    assert(w->queued && !dev.stopped);
    w->queued = false;
    jiffies += 100;
    regs[32] = degrees << 8;
    regs[SENSOR_STATUS0 / 4] = SENSOR_STATUS0_VALID_MASK | code;
    w->work.fn(&w->work);
    assert(w->queued && !gpu.cold.lock.held && !gpu_sample_lock.held);
}

static void change(int uv)
{
    assert(!transition(&gpu, uv, 0));
}

int main(void)
{
    struct tegra_tsensor_group group = { TEGRA124_SOCTHERM_SENSOR_GPU, 128, 65535 };
    struct tegra_tsensor sensor = { .group = &group };
    struct soc soc = { .num_tsensors = 1, .tsensors = &sensor };
    struct tegra_soctherm ts = { .regs = regs, .soc = &soc };
    regs[SENSOR_CONFIG1 / 4] = SENSOR_CONFIG1_TEMP_ENABLE;
    regs[SENSOR_STATUS1 / 4] = SENSOR_STATUS1_TEMP_VALID_MASK;

    assert(!gk20a_volt_cold(&gpu) && rail.uv == 710000);
    gk20a_volt_monitor_init(&gpu);
    assert(!gk20a_volt_cold(&gpu) && rail.uv == 950000);
    gk20a_volt_monitor_start(&gpu);
    change(730000);
    assert(rail.uv == 950000);
    if (!CONFIG_TEGRA_SOCTHERM) {
        assert(!gpu.cold.poll.queued);
        change(1050000);
        assert(rail.uv == 1050000);
        return 0;
    }

    poll(30, 1); /* Provider not ready */
    struct platform_device pdev = { .sensor = &ts };
    assert(!publish(&pdev) && !gpu_soctherm);
    pdev.tegra124 = true;
    /* PM_SLEEP=n leaves both CPU callbacks unset. */
    assert(!publish(&pdev) && !lp_soctherm && gpu_soctherm == &ts);
    jiffies = ULONG_MAX - 300;
    poll(30, 1);
    poll(30, 1);
    assert(rail.uv == 950000);
    poll(16, 2);
    assert(rail.uv == 730000);
    poll(15, 3);
    assert(rail.uv == 730000);
    poll(14, 4);
    assert(rail.uv == 950000);
    poll(15, 5);
    assert(rail.uv == 950000);
    change(820000);
    poll(16, 6);
    assert(rail.uv == 820000);

    /* A fixed pstate and valid registers cannot hide a frozen converter. */
    for (int i = 0; i < 9; i++)
        poll(25, 6);
    assert(rail.uv == 820000);
    poll(25, 6);
    assert(rail.uv == 950000);
    poll(25, 7);
    assert(rail.uv == 820000);

    for (int i = 0; i < 6; i++) {
        ts.inaccessible = i == 0;
        ts.tsensors_pending = i == 1;
        regs[SENSOR_CONFIG0 / 4] = i == 2 ? SENSOR_CONFIG0_STOP : 0;
        regs[SENSOR_TEMP_SW_OVERRIDE / 4] = i == 3;
        regs[SENSOR_STATUS1 / 4] = i == 4 ? 0 : SENSOR_STATUS1_TEMP_VALID_MASK;
        ts.thermctl_lock.held = i == 5;
        poll(30, 8);
        assert(rail.uv == 950000);
        ts.inaccessible = ts.tsensors_pending = ts.thermctl_lock.held = false;
        regs[SENSOR_CONFIG0 / 4] = regs[SENSOR_TEMP_SW_OVERRIDE / 4] = 0;
        regs[SENSOR_STATUS1 / 4] = SENSOR_STATUS1_TEMP_VALID_MASK;
        poll(30, 8);
        assert(rail.uv == 950000);
        poll(30, 9);
        assert(rail.uv == 820000);
    }

    /* A temperature update can land on either side of PLL programming. */
    change(1070000);
    assert(transition(&gpu, 740000, -ETIMEDOUT) == -ETIMEDOUT);
    poll(25, 10);
    assert(rail.uv == 1070000);
    assert(!gk20a_volt_request(&gpu, 740000, 1));
    poll(14, 10);
    assert(rail.uv == 1070000);
    assert(!gk20a_volt_request(&gpu, 740000, -1));
    assert(!gk20a_volt_request(&gpu, 870000, 1));
    poll(25, 11);
    assert(rail.uv == 870000);
    assert(!gk20a_volt_request(&gpu, 870000, -1));

    rail.read_error = -ENODEV;
    assert(gk20a_volt_request(&gpu, 1070000, 1) == -EIO);
    rail.read_error = 0;
    poll(25, 12);
    assert(rail.uv == 870000);
    rail.error = -ENODEV;
    assert(gk20a_volt_request(&gpu, 1070000, 1) == -EIO);
    poll(12, 12);
    rail.error = 0;
    poll(12, 13);
    assert(rail.uv == 950000);
    poll(20, 14);
    assert(rail.uv == 870000);

    change(1050000);
    assert(!gk20a_volt_request(&gpu, 870000, 1));
    rail.error = -EIO;
    assert(gk20a_volt_request(&gpu, 870000, -1) == -EIO);
    assert(rail.uv == 1050000);
    rail.error = 0;
    poll(20, 15);
    assert(rail.uv == 870000);

    dev.error = -EBUSY;
    assert(nouveau_platform_suspend_dvfs(&dev) && gpu.cold.poll.queued);
    dev.error = 0;
    rail.error = -EIO;
    assert(nouveau_platform_suspend_dvfs(&dev) && !dev.stopped && gpu.cold.poll.queued);
    rail.error = 0;
    assert(!nouveau_platform_suspend_dvfs(&dev) && dev.stopped);
    assert(!gpu.cold.poll.queued && rail.uv == 950000);
    rail.uv = 720000;
    assert(!gk20a_volt_cold(&gpu) && rail.syncs == 1 && rail.uv == 950000);
    assert(!nouveau_platform_resume_dvfs(&dev));
    poll(25, 15);
    assert(rail.uv == 950000);
    poll(25, 16);
    assert(rail.uv == 870000);

    for (int i = 0; i < 15; i++) {
        int uv = gk20a_volt_calc_voltage(&gk20a_cvb_coef[i], 2200);
        change(uv);
        assert(rail.uv == uv);
        poll(14, 17);
        assert(rail.uv == max(uv, 950000));
        poll(16, 18);
        assert(rail.uv == uv);
    }
    tegra_soctherm_remove(&pdev);
    assert(!gpu_soctherm);
    change(730000);
    poll(20, 19);
    assert(rail.uv == 950000);
    soc.set_cpu_therm_control = true;
    assert(!publish(&pdev) && lp_soctherm == &ts && gpu_soctherm == &ts);

    /* Active, resumed and failed resumes must all drain before devfreq. */
    for (pm_result = 1; pm_result >= -1; pm_result--) {
        struct nvkm_device_tegra fresh = { .vdd = &rail };
        struct platform_device platform = { .dev = { .gpu = &fresh } };
        gk20a_volt_monitor_init(&fresh);
        if (pm_result > 0)
            gk20a_volt_monitor_start(&fresh);
        else
            platform.dev.stopped = true;
        runtime_called = false;
        int previous = rail.uv;
        nouveau_platform_shutdown(&platform);
        gk20a_volt_monitor_start(&fresh);
        assert(platform.dev.stopped && !fresh.cold.poll.queued && rail.uv == previous);
    }
    assert(!gk20a_volt_monitor_stop(&gpu) && !gpu.cold.poll.queued);
}
"""


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_gk20a_cold.py path-to-applied-linux")
    ColdVoltage.kernel = Path(sys.argv.pop())
    unittest.main(verbosity=2)
