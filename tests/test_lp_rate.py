# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the applied Tegra124 LP transition code against a faulting CAR and CCF."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def functions(src, *names):
    result = ""
    for name in names:
        start = re.search(r"^(?:static )?(?:__always_inline )?(?:bool|void|int) " +
                          name + r"\(", src, re.M).start()
        result += src[start:src.index("\n}", start) + 2] + "\n"
    return result


def defines(src, pattern):
    return "".join(line for line in src.splitlines(True)
                   if re.match(r"^#define\s+(" + pattern + r")\s+", line))


COMMON = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <setjmp.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t s64, ktime_t;
static ktime_t ms, scan_start;
struct group { unsigned id; } cpu = {0}, mem = {1}, gpu_sensor = {2};
struct soc {
    unsigned num_tsensors;
    struct sensor { struct group *group; } tsensors[6];
} chip = {6, {{&mem}, {&gpu_sensor}, {&cpu}, {&cpu}, {&cpu}, {&cpu}}};
struct tegra_soctherm {
    bool cpu_off;
    struct soc *soc;
    ktime_t lp_progress;
    bool lp_busy;
    int thermctl_lock;
};
static struct tegra_soctherm sensors = {true, &chip}, *lp_soctherm = &sensors;
#define last_thermal sensors.lp_progress
#define ktime_get() ms
#define ktime_add_ms(t,d) ((t)+(d))
#define ktime_sub(t,d) ((t)-(d))
#define ktime_sub_ms(t,d) ((t)-(d))
#define ktime_ms_delta(t,b) ((t)-(b))
#define ktime_before(t,end) ((t)<(end))
#define msecs_to_jiffies(t) (t)
#ifndef __always_inline
#define __always_inline inline
#endif
#define BIT(n) (1U << (n))
#define GENMASK(h,l) ((~0U >> (31-(h))) & (~0U << (l)))
#define FIELD_GET(m,v) (((v)&(m)) >> __builtin_ctz(m))
#define FIELD_PREP(m,v) (((v) << __builtin_ctz(m)) & (m))
#define IS_ERR(p) (!(p))
#define IS_ERR_OR_NULL IS_ERR
#define PTR_ERR(p) (-ENOENT)
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v,x) ((v) = (x))
#define __free(kind)
#define swap(a,b) do { __typeof__(a) saved = a; a = b; b = saved; } while (0)
#define max(a,b) ((a) > (b) ? (a) : (b))
#define MILLI 1000
static u32 regs[0x600/4];
static void *clk_base = regs;
static unsigned long pll_ref_freq = 12000000;
#define CAR(x) (&regs[(x)/4])
#define readl(p) (*(u32 *)(p))
#ifndef EUCLEAN
#define EUCLEAN 117
#endif
static unsigned elapsed, programmed, rewrites, selections;
#define udelay(t) (elapsed += (t))

enum fault { OK, BUSY, BAD_CCF, SET_FAIL, IGNORED, TIMEOUT, NO_LOCK,
             MUX_FAIL, STALE, CANCEL, RAISE, LOWER, LOW, HOT, OVERHEAT, LOST, STOP,
             GPU_MIN, GPU_MAX, THROTTLE, BAD_RUN, BAD_IDLE, DROP_WAKE, DROP_G, GPU_MISSING,
             GPU_HIGH, GPU_LATE, GPU_ERROR, GPU_CHANGE, GPU_WAIT, GPU_BUSY,
             STUCK, DROP_OFF, DROP_TIMEOUT, DROP_IDDQ, SLEEPING, LONG_TRIP,
             SLOW_CORE, SLOW_POLL, SLOW_RUN, LATE_GPU, RETRY_GPU, LATE_MUX, LATE_WAKE, NO_SLEEP,
             LOOKUP, LATE_ENTRY, LATE_QOS, LATE_PARK, LATE_VOTE, LATE_CONFIRM, LATE_PREPARE, LATE_LOCK,
             INNER_LOCK, EXACT_LOCK, FIRST_READ, STALE_LOCK, LAST_CODE, LAST_READ, EXACT_READ, VALID_CODE,
             CPU_OK, CPU_EDGE, CPU_LOCK, CPU_CODE, CPU_READ, CPU_GROUP, CPU_FAIL,
             LATE_X, LATE_ENABLE, CANCEL_PARK, CANCEL_VOTE, LATE_CANCEL, LATE_STOP,
             SUPERSEDE, SUPERSEDE_LEAVE, SUPERSEDE_LATE, SUPERSEDE_ERROR, SUPERSEDE_DRIVER, SUPERSEDE_EMC,
             MAX_AT_MUX, NO_EMC, LOST_EMC, LATE_EMC,
             LAST_STATE, LAST_PLLP, IRQ_ACTIVE, IRQ_SHARED, IRQ_DELAY, IRQ_STALE, IRQ_LATE,
             IRQ_TARGET, IRQ_STOP, IRQ_REVOKED, IRQ_RELEASE, IRQ_POST, IRQ_LIMIT,
             IRQ_BAD_GPU, IRQ_LATE_GPU, IRQ_SEEN_STOP, IRQ_SCAN_TARGET, IRQ_SCAN_STOP,
             IRQ_SUMMARY, IRQ_ICC, IRQ_SUSPENDED, IRQ_CLOCK, IRQ_HIGH, IRQ_ZERO, IRQ_PM_DISABLED,
             IRQ_PM_TRANSITION, IRQ_CANCEL, IRQ_CANCEL_POST,
             PREPARE_BUSY, PREPARE_LATE,
             EMC_ACTIVE, EMC_STUCK, EMC_LATE, EMC_STOP,
             EMC_CAP, EMC_HOT, EMC_REF, EMC_OVERRUN, EMC_INVALID, CORE_BUSY, PM_POLL, PM_ENTRY, PM_RATE };
enum pm_fault { PM_OK, PM_BUSY, PM_STOP, PM_TARGET, PM_CAP, PM_ZERO_TARGET, PM_HOT, PM_REF,
                PM_QOS, PM_REQUEST, PM_VOTE, PM_EMC, PM_ERROR, PM_DISABLED, PM_LOST, PM_STALE, PM_MARGIN,
                PM_HIGH, PM_ZERO, PM_READ, PM_CORE, PM_CLOCK, PM_FINAL, PM_AGAIN, PM_LATE,
                PM_CANCEL_WAIT, PM_CANCEL_EMC, PM_CANCEL, PM_CANCEL_READ,
                PM_GAP_MIN, PM_GAP_REQUEST };
static enum pm_fault event;
static int pm_start, pm_duration, pm_ready, pm_wakeup;
static bool pm_mutex, pm_suspend, pm_irq_after;
static unsigned changes, pm_attempts, pm_probes, pm_memory, pm_delay, pm_before, pm_irq;
static ktime_t pm_elapsed(void)
{
    return ms - last_thermal;
}
static enum fault fault;
static unsigned int held, checks, polls, lookups, samples, votes;
static bool delayed;
static bool exclusive, on;
static unsigned long lp_stop;
static jmp_buf restart;
static void writel(u32 value, void *p)
{
    if (p == CAR(0x368) && fault == DROP_G && value == 0x20005555)
        return;
    if (p == CAR(0x518)) {
        assert(exclusive && !(*CAR(0xe0) & BIT(30)));
        if (!value) {
            assert(*CAR(0x518) == 8);
            elapsed = programmed = 0;
            if (fault == DROP_WAKE)
                return;
        } else if (fault == DROP_IDDQ) {
            return;
        }
    }
    *(u32 *)p = value;
}
"""

CLOCKS = r"""
static unsigned ceiling, park_delay;
static bool emc_locked;
static int tegra124_actmon_lock(unsigned khz, bool lp)
{
    assert(lp && !emc_locked);
    if (fault == NO_EMC) return -EBUSY;
    if (fault == LATE_EMC) ms += 300;
    emc_locked = true;
    return 0;
}
static bool tegra124_actmon_unlock(void)
{
    assert(emc_locked);
    emc_locked = false;
    return fault != LOST_EMC;
}
#define tegra124_cpufreq_lp_allowed(khz) ((khz) <= ceiling)
#define tegra124_cpufreq_lp_bridge() ((void)0)
static bool selecting;
static unsigned probes;
#undef readl
static u32 readl(const void *reg)
{
    u32 value = *(const u32 *)reg;

    /* Both parked samples pass. Change only the final read before the mux. */
    if (selecting && fault == LAST_STATE && reg == CAR(CAR_CCLKLP_POLICY) && ++probes == 3)
        return value & ~CCLK_STATE;
    if (selecting && fault == LAST_PLLP && reg == CAR(CAR_PLLP_BASE) && ++probes == 3)
        return value & ~PLLP_LOCK;
    return value;
}
static int tegra124_cpufreq_lp_select(unsigned khz, ktime_t deadline,
                                     int (*select)(unsigned, ktime_t, bool *))
{
    unsigned before = selections;
    bool attempted = false;
    selecting = true;
    int err = select(khz, deadline, &attempted);
    selecting = false;
    assert(attempted == (selections != before));
    return err;
}
struct clk { struct clk *parent; unsigned long rate; const char *name; };
static struct clk bridge = { NULL, BRIDGE_RATE }, pllp = { NULL, PLLP_RATE, "pll_p" };
static struct clk x, half = { &x, 0, "pll_x_out0" }, g, lp;
#define TEGRA124_CLK_PLL_X 0
static struct clk *clks[] = {&x};
static struct clk *cclk[CCLK_NUM] = { &g, &lp, &bridge, &pllp }, *cclk_x;
static bool cclk_g_moved = true, cclk_x_enabled;
static u32 cclk_g_policy = 0x200088f8;
#define cclk_on_g() false
#define clk_get_parent(c) ((c)->parent)
static unsigned long clk_get_rate(struct clk *c)
{
    if (!delayed && fault == LATE_PREPARE && votes && checks == 1) {
        delayed = true;
        ms += 110;
    }
    return c->rate;
}
#define clk_is_match(a,b) ((a) == (b))
#define __clk_get_hw(c) (c)
#define __clk_get_name(c) ((c)->name)
#define clk_hw_get_parent_by_index(c,i) ((i) == 9 ? &half : NULL)
static struct clk *clk_get_sys(void *dev, const char *id)
{
    if (fault == LATE_X && polls)
        ms += 110;
    return !strcmp(id,"pll_x") ? &x : NULL;
}
#define clk_hw_is_prepared(c) (fault == BUSY || on)
#define __clk_get_enable_count(c) on
#define clk_put(c) ((void)0)
static int clk_rate_exclusive_get(struct clk *c)
{
    assert(c == &x && !exclusive);
    exclusive = true;
    return 0;
}
static void clk_rate_exclusive_put(struct clk *c)
{
    assert(c == &x && exclusive && !on);
    exclusive = false;
}
static void parked(void)
{
    assert(lp.parent == &bridge && g.parent == &bridge);
    assert((*CAR(0x370) & 0x100ff) == 0x55 && !*CAR(0x374));
    assert((*CAR(0x368) & 0xf0) == 0x50 && *CAR(0xa8) == 0x06070000);
}
static void program(void)
{
    parked();
    assert(exclusive && !on && held >= 800000 && checks);
    assert(*CAR(0x368) == 0x20005555 && !*CAR(0x518) && elapsed >= 2);
    assert(!(*CAR(0xe0) & BIT(30)));
    programmed++;
    *CAR(0xe0) = fault == IGNORED ? 0x106701 : 0x106801;
}
static int clk_set_rate(struct clk *c, unsigned long rate)
{
    assert(c == &x && rate == 624000000 && !*CAR(0x518));
    if (fault == SET_FAIL)
        return -EBUSY;
    if (x.rate == rate)
        return 0;
    if (*CAR(0xe0) != 0x106801)
        program();
    x.rate = rate;
    half.rate = fault == BAD_CCF ? rate : rate / 2;
    return 0;
}
#define clk_hw clk
struct params { unsigned flags, iddq_reg, iddq_bit_idx, reset_reg, reset_bit_idx; };
struct tegra_clk_pll { struct params *params; void *lock; };
#define TEGRA_PLL_REQUIRE_LOCK 1
#define TEGRA_PLL_VERIFY_RATE 2
#define TEGRA_PLLX_T124 4
#define TEGRA_PLL_BYPASS 8
#define TEGRA_PLLM 16
#define PLL_BASE_ENABLE BIT(30)
#define PLL_BASE_BYPASS BIT(31)
#define PMC_PLLP_WB0_OVERRIDE_PLLM_ENABLE BIT(12)
#define readl_relaxed(p) 0
#define writel_relaxed(v,p) ((void)0)
static struct params params = {TEGRA_PLL_REQUIRE_LOCK | TEGRA_PLLX_T124, 0x518, 3};
static struct tegra_clk_pll pll_x = { &params };
#define to_clk_pll(hw) (&pll_x)
#define spin_lock_irqsave(l,f) ((void)(f))
#define spin_unlock_irqrestore(l,f) ((void)(f))
#define clk_pll_is_enabled(hw) (!!(*CAR(0xe0) & BIT(30)))
#define clk_pll_wait_for_lock(pll) (fault == TIMEOUT || fault == DROP_TIMEOUT ? -ETIMEDOUT : 0)
#define tegra124_pll_rate_matches(hw,pr,r) true
#define pll_clk_start_ss(pll) ((void)0)
#define pll_readl_base(p) (*CAR(0xe0))
#define pll_readl(r,p) (*CAR(r))
#define pll_writel(v,r,p) writel(v,CAR(r))
struct tegra_clk_pll_freq_table { int n; };
#define _pll_ramp_calc_pll(hw,cfg,r,ref) ((cfg)->n = (r) * 2 / (ref), 0)
#define _update_pll_mnp(p,cfg) do { assert((cfg)->n == 104); ++rewrites; program(); } while (0)
static void pll_writel_base(u32 v, struct tegra_clk_pll *pll)
{
    parked();
    assert(exclusive && !(v & BIT(30)));
    if (fault != DROP_OFF && fault != DROP_TIMEOUT)
        *CAR(0xe0) = v & ~BIT(27);
}
static void _clk_pll_enable(struct clk *c)
{
    parked();
    assert(c == &x && !on && exclusive && programmed && !*CAR(0x518));
    *CAR(0xe4) = BIT(18);
    *CAR(0xe0) |= BIT(30) | (fault == NO_LOCK || fault == TIMEOUT ? 0 : BIT(27));
}
static void _clk_pll_disable(struct clk *c);
static void clk_disable_unprepare(struct clk *c)
{
    assert(on && exclusive);
    _clk_pll_disable(c);
    on = false;
}
static int clk_pll_enable(struct clk *hw);
static int clk_prepare_enable(struct clk *c)
{
    int ret = clk_pll_enable(c);
    if (fault == LATE_ENABLE)
        ms += polls ? 110 : 260;
    on = !ret;
    return ret;
}
static int clk_set_parent(struct clk *c, struct clk *p)
{
    u32 *policy = CAR(0x370);
    unsigned shift = (*policy >> 28) == 1 ? 0 : 4;
    assert(c == &lp && held);
    if (p == &bridge && polls && lp.parent != &bridge) {
        ms += park_delay;
        if (fault == LATE_PARK)
            ms += 110;
        if (fault == CANCEL_PARK)
            lp_stop = BIT(LP_STOP_LEAVE);
    }
    if (p != &bridge) {
        parked();
        assert(emc_locked && checks >= 2 && !lp_stop);
        assert(ms - last_thermal < TEGRA124_LP_CHECK_MS);
        selections++;
        if (fault == MAX_AT_MUX)
            ceiling = 204000;
        if (fault == LATE_MUX)
            ms += 300;
        assert((p == &half && on && held >= 800000) || (p == &pllp && held >= 850000));
        if (fault == MUX_FAIL)
            return -EIO;
        if (fault == STALE)
            goto cache;
    } else if (fault == STUCK && on) {
        return -EUCLEAN; /* A failed mux must never look like a safe shutdown. */
    }
    *policy = (*policy & ~(15U << shift)) | ((p == &half ? 8 : p == &pllp ? 4 : 5) << shift);
cache:
    c->parent = p;
    c->rate = p->rate;
    return 0;
}
"""

POLICY = r"""
enum rpm_status { RPM_ACTIVE, RPM_RESUMING, RPM_SUSPENDING, RPM_SUSPENDED };
struct device {
    int driver;
    struct device *parent;
    void *driver_data;
    struct {
        bool lock, disabled;
        int runtime_error;
        enum rpm_status runtime_status;
    } power;
};
struct profile { int (*try_get_cur_freq)(struct device *, unsigned long *); };
struct devfreq { struct device dev; struct profile *profile; };
struct device_node { unsigned long hz; };
struct dev_pm_opp { struct device_node *np; struct clk *clk; unsigned level; };
static struct device_node row312 = {312000000}, row408 = {408000000}, dep_node;
static struct dev_pm_opp low = {&row312, &half, 800000}, high = {&row408, &pllp, 850000};
static struct dev_pm_opp core_opp = {&dep_node};
static unsigned voltage = 950000;
static bool diagnostic;
struct nouveau_drm { bool lost, sleeps_off, unplugged; };
static struct nouveau_drm gpu_drm;
static struct device client = {.driver = 1, .driver_data = &gpu_drm}, core_client, *lp_core = &core_client;
#define dev_to_genpd_dev(d) (d)
#define dev_pm_opp_find_freq_exact(d,hz,avail) \
    ((hz) == 408000000 ? &high : (hz) == 312000000 && diagnostic && (avail) ? &low : NULL)
#define dev_pm_opp_find_level_exact(d,l) (&core_opp)
#define dev_pm_opp_get_required_pstate(o,i) ((o)->level)
#define dev_pm_opp_get_voltage(o) voltage
#define dev_pm_opp_get_of_node(o) ((o)->np)
#define of_device_is_available(n) (!!(n))
#define of_property_count_u64_elems(n,k) 1
#define of_property_count_u32_elems(n,k) 1
#define of_count_phandle_with_args(n,k,c) 1
#define of_property_read_u64(n,k,p) ((*(p) = (n)->hz), 0)
#define of_parse_phandle(n,k,i) (&dep_node)
static struct clk *of_clk_get(struct device_node *n, int index)
{
    assert(!held && !lp_running);
    if (fault == LOOKUP)
        ms += 110;
    lookups++;
    return n == &row312 ? low.clk : high.clk;
}

static int dev_pm_genpd_set_performance_state(struct device *d, unsigned level)
{
    parked();
    assert(d == lp_core && !on && !exclusive);
    if ((fault == RAISE && held == 800000 && level == 850000) ||
        (fault == LOWER && held == 850000 && level == 800000))
        return -EIO;
    if (level && polls) {
        votes++;
        if (fault == CANCEL_VOTE || fault == LATE_CANCEL)
            lp_stop = BIT(LP_STOP_LEAVE);
        if (fault == LATE_VOTE || fault == LATE_CANCEL)
            ms += 110;
    }
    held = level;
    if (level) checks = 0;
    return 0;
}
static int tegra124_pmc_core_confirm(unsigned uv)
{
    assert(uv == voltage && held >= 800000);
    checks++;
    if (fault >= SUPERSEDE && fault <= SUPERSEDE_DRIVER && votes == 1 && checks == 1) {
        lp_target = lp_target == 408000 ? 312000 : 408000;
        if (fault == SUPERSEDE_LATE) ms += 110;
        if (fault >= SUPERSEDE_LEAVE && fault <= SUPERSEDE_ERROR)
            lp_stop = BIT(LP_STOP_LEAVE);
        if (fault == SUPERSEDE_ERROR || fault == SUPERSEDE_DRIVER)
            return -ECANCELED;
    }
    if (fault == LATE_CONFIRM && checks == 1 && polls)
        ms += 110;
    if ((fault == SLOW_CORE && checks == 2) || (fault == SLOW_RUN && checks == 3))
        ms += 300;
    if (fault == SLOW_POLL && checks >= 2)
        ms += 110;
    if (fault == NO_SLEEP && checks == 2)
        ms += 170;
    if ((fault == LATE_GPU || fault == RETRY_GPU) && checks == 2)
        ms += 240;
    if (fault == PM_POLL && polls && checks == 3) ms += pm_before;
    if (fault == PM_POLL && checks == 4) {
        if (event == PM_CORE) return -EIO;
        if (event == PM_CLOCK) *CAR(0x370) ^= 1;
        if (event == PM_FINAL) changes++;
        if (event == PM_LATE) ms += 250;
    }
    if (fault == CORE_BUSY && polls) return -EBUSY;
    return fault == LOW && polls ? -EIO : 0;
}
static unsigned contention, cancel_at, cancel_reason;
static unsigned lp_mode = LP_MODE_ALWAYS;
enum cause { LEAVE, RESOURCE, ZERO, OFF_RESOURCE, OFF_ZERO, CAP, CAP_LEAVE, NEW_LEAVE, TRANSIENT_ZERO };
static enum cause cause;
static void request_stop(void)
{
    if (cause == OFF_RESOURCE || cause == OFF_ZERO)
        lp_mode = LP_MODE_OFF;
    if (cause == RESOURCE || cause == OFF_RESOURCE)
        lp_stop = BIT(LP_STOP_RESOURCE);
    if (cause == ZERO || cause == OFF_ZERO || cause == TRANSIENT_ZERO)
        lp_target = 0;
    if (cause == CAP || cause == CAP_LEAVE) ceiling = 204000;
    if (cause == NEW_LEAVE)
        lp_target = lp_running == 408000 ? 312000 : 408000;
    if (cause == LEAVE || cause == CAP_LEAVE || cause == NEW_LEAVE || lp_mode == LP_MODE_OFF)
        lp_stop |= BIT(LP_STOP_LEAVE);
}
static int tegra124_emc_lp_voltage(unsigned *uv)
{
    if (fault == SUPERSEDE_EMC && votes == 1 && !lp_running) {
        lp_target = lp_target == 408000 ? 312000 : 408000;
        return -EBUSY;
    }
    if (fault == PREPARE_BUSY || fault == PREPARE_LATE)
        return -EBUSY;
    *uv = 800000;
    return 0;
}
static unsigned irq_duration = 113;
static int tegra124_actmon_lp_check(unsigned khz, unsigned *uv)
{
    assert(khz == lp_running);
    if (fault == PM_POLL) {
        if (!uv) {
            ms += pm_delay;
        } else if (pm_attempts && pm_elapsed() < pm_start + pm_duration) {
            pm_probes++;
            if (event == PM_CANCEL_EMC && pm_elapsed() >= 32) {
                request_stop();
                return -EIO;
            }
            if (event == PM_VOTE && pm_elapsed() >= 32) return -EAGAIN;
            if (event == PM_EMC && pm_elapsed() >= 32) return -EIO;
            if (pm_elapsed() < pm_irq) return -EBUSY;
        } else {
            pm_memory++;
            if (pm_elapsed() < pm_irq && (!pm_irq_after || pm_memory > 1)) return -EBUSY;
        }
    }
    if (fault >= IRQ_ACTIVE && fault <= IRQ_CANCEL_POST) {
        if (!uv) {
            assert(!contention && samples == polls);
            if (fault == IRQ_REVOKED) return -EAGAIN;
            if (fault == IRQ_POST || fault == IRQ_CANCEL_POST) return 0;
            if (fault == IRQ_SEEN_STOP) lp_stop = BIT(LP_STOP_LEAVE);
            if (fault == IRQ_LATE) ms += 100;
            return -EBUSY;
        }
        assert(samples == polls + 1);
        contention++;
        if (fault == IRQ_RELEASE) return -EAGAIN;
        unsigned duration = fault == IRQ_ACTIVE ? 17 : fault == IRQ_POST ? 18 : irq_duration;
        if (fault == IRQ_LIMIT || fault == IRQ_CANCEL || fault == IRQ_CANCEL_POST ||
            ms - last_thermal < duration)
            return -EBUSY;
    }
    if (fault >= EMC_ACTIVE && fault <= EMC_INVALID && uv) {
        if (fault == EMC_STUCK || ++contention <= 2) {
            if (fault == EMC_LATE) ms += 249;
            return -EBUSY;
        }
        if (fault == EMC_INVALID) return -EAGAIN;
    }
    return uv ? tegra124_emc_lp_voltage(uv) : 0;
}
#define tegra124_pmc_core_ready() true
static struct { struct device *dev; } lp_gpu_qos = {&client};
static unsigned reads;
static bool locked, powered;
static unsigned gpu_stop, gpu_attempts, busy_ms;
static bool gpu_sleeping(void)
{
    return fault == SLEEPING || fault == IRQ_SUSPENDED;
}
static void sleep_range(unsigned hi)
{
    assert(!locked && !powered && !client.power.lock && !emc_locked);
    ms += hi / 1000;
    if (fault == PM_POLL && hi == 1500 && (pm_elapsed() == 60 || pm_elapsed() == 90)) {
        if (event == PM_GAP_MIN) changes = pm_elapsed() == 60;
        if (event == PM_GAP_REQUEST) lp_gpu_qos.dev = pm_elapsed() == 60 ? NULL : &client;
    }
    if (fault == PM_POLL && hi == 1500 && pm_wakeup && pm_elapsed() == 24)
        ms = last_thermal + pm_wakeup;
    if (fault == PM_POLL && hi == 1500 && pm_elapsed() == 32) {
        if (event == PM_CANCEL_WAIT) request_stop();
        if (event == PM_STOP) lp_stop = BIT(LP_STOP_RESOURCE);
        if (event == PM_TARGET) lp_target = lp_running == 408000 ? 312000 : 408000;
        if (event == PM_CAP) ceiling = 204000;
        if (event == PM_ZERO_TARGET) lp_target = 0;
        if (event == PM_HOT) fault = THROTTLE;
        if (event == PM_REF) *CAR(0x50) = 0;
        if (event == PM_QOS) changes++;
        if (event == PM_REQUEST) lp_gpu_qos.dev = NULL;
        if (event == PM_ERROR) client.power.runtime_error = -EIO;
        if (event == PM_DISABLED) client.power.disabled = true;
        if (event == PM_STALE) ms += 250;
        if (event == PM_MARGIN) ms = last_thermal + 150;
    }
    if (hi != 1500 || !contention)
        return;
    if (gpu_stop && ms - last_thermal == gpu_stop) lp_stop = BIT(LP_STOP_LEAVE);
    if (fault == IRQ_STOP || fault == EMC_STOP) request_stop();
    if (fault == IRQ_TARGET) lp_target = 312000;
    if ((fault == IRQ_CANCEL || fault == IRQ_CANCEL_POST) && ms - last_thermal == cancel_at) {
        if (cancel_reason == 0) lp_stop = BIT(LP_STOP_LEAVE);
        if (cancel_reason == 1) lp_target = lp_running == 408000 ? 312000 : 408000;
        if (cancel_reason == 2) ceiling = 204000;
    }
    if (fault == EMC_CAP) ceiling = 204000;
    if (fault == EMC_REF) *CAR(0x50) = 0;
    if (fault == EMC_OVERRUN) ms += 249;
}
#define usleep_range(lo,hi) sleep_range(hi)
#undef spin_lock_irqsave
#undef spin_unlock_irqrestore
#define spin_lock_irqsave(l,f) do { assert(!*(l)); *(l) = true; (f) = 1; } while (0)
#define spin_unlock_irqrestore(l,f) do { assert(*(l) && (f)); *(l) = false; } while (0)
#define pm_runtime_enabled(d) (assert((d)->power.lock), !(d)->power.disabled)
#define pm_runtime_suspended(d) ((d) != lp_core && (assert((d)->power.lock && locked), \
                                 (d)->power.runtime_status == RPM_SUSPENDED))
#define dev_get_drvdata(d) (assert(locked), (d)->driver_data)
#define device_lock_assert(d) assert(locked && (d) == &client)
#define drm_dev_is_unplugged(dev) (drm->unplugged)
static bool device_trylock(struct device *d)
{
    assert(!locked);
    d->power.runtime_status = gpu_sleeping() ? RPM_SUSPENDED : RPM_ACTIVE;
    locked = fault != GPU_BUSY;
    if ((contention && fault == IRQ_PM_TRANSITION) || fault == PM_ENTRY ||
        (fault == PM_RATE && polls))
        d->power.runtime_status = RPM_RESUMING;
    if (fault == PM_POLL && lp_running) {
        assert(samples == 2 && !d->power.lock);
        pm_attempts++;
        if (pm_elapsed() >= pm_start && pm_elapsed() < pm_start + pm_duration) {
            d->power.runtime_status = pm_suspend ? RPM_SUSPENDING : RPM_RESUMING;
            locked = !pm_mutex;
        } else if (pm_elapsed() >= pm_start + pm_duration) {
            if (pm_suspend || event == PM_LOST) d->power.runtime_status = RPM_SUSPENDED;
            if (event == PM_LOST) gpu_drm.lost = true;
            if ((event == PM_BUSY && (!pm_ready || pm_elapsed() < pm_ready)) ||
                (event == PM_AGAIN && checks == 4)) locked = false;
        }
    }
    return locked;
}
static void device_unlock(struct device *d)
{
    assert(locked && !powered);
    locked = false;
}
static int pm_runtime_get_if_active(struct device *d)
{
    assert(locked && !powered);
    if (contention && fault == IRQ_PM_DISABLED) return -EINVAL;
    if (d->power.disabled) return -EINVAL;
    powered = d->power.runtime_status == RPM_ACTIVE;
    return powered;
}
static void pm_runtime_put(struct device *d)
{
    assert(locked && powered);
    powered = false;
}
struct mutex { bool held; };
struct gk20a_devfreq { struct mutex lock, sample_lock; bool off, resuming; };
struct nvkm_subdev { int index; };
struct nvkm_clk { struct clock_ops { int prog; } *func; };
struct gk20a_clk { struct nvkm_clk base; struct mutex pll_lock; struct gk20a_devfreq *devfreq; };
static struct gk20a_devfreq gd;
static struct nvkm_subdev sub;
static struct clock_ops ops = {1};
static struct gk20a_clk gpc = {{&ops}, {false}, &gd};
static struct mutex *busy_lock;
static bool pll_disabled, summary;
#define gk20a_clk_prog 1
#define nvkm_device_subdev(dev,t,i) (&sub)
#define nvkm_clk(s) (&gpc.base)
#define gk20a_clk(b) (&gpc)
#define gk20a_pllg_is_enabled(c) (!pll_disabled)
static bool mutex_trylock(struct mutex *lock)
{
    assert(powered && locked);
    if (lock == &gd.sample_lock) gpu_attempts++;
    if (lock == &gpc.pll_lock) assert(gd.sample_lock.held);
    if (lock->held || (contention && lock == busy_lock && ms - last_thermal < busy_ms))
        return false;
    lock->held = true;
    return true;
}
static void mutex_unlock(struct mutex *lock)
{
    assert(lock->held);
    if (lock == &gd.sample_lock) assert(!gpc.pll_lock.held);
    lock->held = false;
}
#define nv_clk_src_gpc 0
static int nvkm_clk_read(struct nvkm_clk *base, int src)
{
    assert(locked && powered && !gpu_sleeping() && !pll_disabled);
    assert(gd.sample_lock.held && gpc.pll_lock.held && base == &gpc.base);
    if (fault == IRQ_ICC && contention && ms - last_thermal < irq_duration)
        assert(gd.lock.held && ms == last_thermal);
    reads++;
    if (fault == PM_POLL && lp_running) {
        assert(ms - last_thermal >= pm_start + pm_duration);
        if (event == PM_CANCEL || event == PM_CANCEL_READ) request_stop();
        if (event == PM_READ || event == PM_CANCEL_READ) return -EIO;
        if (!pm_ready || pm_elapsed() < pm_ready) {
            if (event == PM_HIGH) return 852000;
            if (event == PM_ZERO) return 0;
        }
    }
    if (fault == IRQ_BAD_GPU && contention) return -EIO;
    if (fault == IRQ_LATE_GPU && contention && ms - last_thermal >= 113) return -EIO;
    if (fault == LATE_GPU)
        ms += 10;
    if (fault == RETRY_GPU)
        return -EAGAIN;
    if (fault == GPU_LATE)
        ms += 30;
    if (fault == GPU_WAIT && polls)
        changes++;
    if (fault == GPU_ERROR) return -EIO;
    if (contention && fault == IRQ_ZERO) return 0;
    return fault == GPU_HIGH || (contention && fault == IRQ_HIGH) ? 852000 : 708000;
}
"""
GPU = r"""
static struct profile profile = {gk20a_devfreq_try_get_cur_freq};
static struct devfreq df_gpu = {{1, &client}, &profile}, *managed = &df_gpu;
#define ERR_PTR(e) NULL
#define devm_devfreq_dev_release 1
static void *devres_find(struct device *dev, int release, void *match, void *data)
{
    device_lock_assert(dev);
    if (summary && contention && ms - last_thermal < irq_duration)
        assert(ms == last_thermal);
    return fault == GPU_MISSING ? NULL : &managed;
}
#define DEV_PM_QOS_MAX_FREQUENCY GPU_MAX
#define DEV_PM_QOS_MIN_FREQUENCY GPU_MIN
#define dev_pm_qos_read_value(d,q) (assert((d) && (d) == lp_gpu_qos.dev), \
    fault == (q) || (changes && (q)==GPU_MIN) ? 852000 : (q)==GPU_MIN ? 0 : 708000)
#define tegra124_cpu_therm_control_pending() (fault == THROTTLE || (fault == EMC_HOT && contention))
#define smp_load_acquire(p) (*(p))
#define TEGRA124_SOCTHERM_SENSOR_CPU 0
#define for_each_set_bit(i,b,n) for (i = 0; i < (n); i++) if (*(b) & BIT(i))
#define __clear_bit(i,b) (*(b) &= ~BIT(i))
static unsigned guards, attempts;
static bool steady, on_lp, cpu_started;
static unsigned stops, cpu_reads;
static ktime_t cpu_start, fallback;
static int fatal_error;
static bool thermal_lock(void)
{
    if (cpu_started) {
        if (fault == CPU_LOCK && attempts == 1 && ms == cpu_start + 2 && !cpu_reads)
            ms += 500;
        return true;
    }
    if (!polls || (on_lp && !stops))
        return true;
    if (++guards == 1 && fault == LATE_LOCK)
        ms += 110;
    if (guards == 2) {
        if (fault == INNER_LOCK)
            ms += 110;
        if (fault == EXACT_LOCK)
            ms += 100;
        if (fault == STALE_LOCK)
            ms += 600;
    }
    return true;
}
#define scoped_guard(l,p) if (thermal_lock())
static bool soctherm_sensor_moved(struct tegra_soctherm *ts, unsigned i)
{
    if (i >= 2) {
        assert(cpu_started && i < 6);
        if (i == 5 && (fault == CPU_FAIL || (fault == CPU_CODE && attempts == 1)))
            return ms >= cpu_start + 500;
        return true;
    }
    assert(!cpu_started);
    if (!i) {
        samples++;
        scan_start = ms;
        if ((fault == SLOW_POLL || fault == NO_SLEEP) && checks >= 2)
            assert(ms - last_thermal == (fault == SLOW_POLL ? 150 : 170));
        return true;
    }
    if (fault == SLOW_POLL || fault == NO_SLEEP)
        return ms - scan_start >= 400;
    if (polls && fault == LAST_CODE)
        return ms - scan_start >= 502;
    if (polls && (fault == LAST_READ || fault == EXACT_READ || fault == VALID_CODE))
        return ms - scan_start >= 498;
    return true;
}
static int soctherm_lp_temp(struct tegra_soctherm *ts, int *temp)
{
    if (polls && fault == IRQ_SHARED) ms += 6;
    if (polls && fault == IRQ_POST) ms += 12;
    if (polls && fault == IRQ_SCAN_STOP) lp_stop = BIT(LP_STOP_LEAVE);
    if (polls && fault == IRQ_SCAN_TARGET) lp_target = 312000;
    if (polls && fault == IRQ_STALE)
        ms += 100;
    if (polls && fault == FIRST_READ)
        ms += 110;
    if (polls && ms - scan_start == 498 && (fault == LAST_READ || fault == EXACT_READ))
        ms += fault == LAST_READ ? 6 : 2;
    if (fault == GPU_CHANGE && polls)
        changes++;
    if (fault == CANCEL)
        lp_stop = BIT(LP_STOP_LEAVE);
    *temp = fault == HOT ? 61000 : fault == OVERHEAT && polls ? 71000 : 60000;
    return fault == LOST && polls ? -ENODATA : 0;
}
#define guard(l) (void)
#define schedule_delayed_work(w,t) ((void)0)
static void soctherm_stop_cpu(struct tegra_soctherm *ts, bool off)
{
    assert(ts->cpu_off && ts->lp_busy && on_lp);
    cpu_started = !off;
    if (off) {
        stops++;
        guards = 0;
        fallback = ms;
    } else {
        cpu_start = ms;
        attempts++;
    }
}
static bool soctherm_sensor_baseline(struct tegra_soctherm *ts, unsigned i)
{
    assert(cpu_started && i >= 2);
    /* Exercise the non-CPU fallback on the first attempt for LP faults. */
    return attempts > 1 || (fault >= CPU_OK && fault <= CPU_FAIL);
}
static bool soctherm_sensor_read(struct tegra_soctherm *ts, struct sensor *ch, int *temp)
{
    assert(cpu_started && ch->group == &cpu && ms < cpu_start + 500);
    cpu_reads++;
    if (ch == &chip.tsensors[5] && attempts == 1) {
        if (fault == CPU_READ)
            ms += 502;
        if (fault == CPU_EDGE)
            ms += 497;
    }
    return true;
}
static unsigned soctherm_unready_groups(struct tegra_soctherm *ts)
{
    if (fault == CPU_GROUP && attempts == 1)
        ms += 498;
    return 0;
}
static bool soctherm_lp_verify(struct tegra_soctherm *ts)
{
    return cpu_started && !ts->cpu_off;
}
#define lp_dfll_stop() 0
#define hrtimer_cancel(t) ((void)0)
static int lp_switch(bool enter)
{
    assert(on_lp != enter);
    if (!enter)
        assert(cpu_started && !sensors.cpu_off && !sensors.lp_busy);
    on_lp = enter;
    return 0;
}
static int tegra124_soctherm_cpu_off(ktime_t *deadline)
{
    assert(on_lp);
    sensors.cpu_off = sensors.lp_busy = true;
    *deadline = ms + TEGRA124_LP_CHECK_MS;
    return 0;
}
static int lp_power_off(ktime_t deadline)
{
    ms += 150;
    polls = 1;
    return 0;
}
static struct { int asked; } lp_stats;
static int latency;
#define lp_fatal(msg,err) do { fatal_error = (err); longjmp(restart,1); } while (0)
#define pr_err(...) ((void)0)
static unsigned int lp_load(unsigned int scale)
{
    (void)scale;
    return 0;
}
#define lp_dark() false
#define lp_because(why) ((void)0)
static unsigned int lp_stay_ms;
static bool lp_ran;
#define lp_dog(ms) ((void)0)
#define cpu_latency_qos_update_request(req,v) do { \
    if (fault == LATE_QOS && polls && lp_running && !lp_stop) ms += 110; \
    latency = (v); \
} while (0)
#define PM_QOS_DEFAULT_VALUE (-1)
#define wait_event_idle_timeout(q,w,t) do { \
    tick(t); assert((w) || !lp_stop); \
    if (cause == TRANSIENT_ZERO) lp_target = lp_running; \
} while (0)
static void tick(s64 wait)
{
    assert(wait > 0 && wait <= 150);
    ms += wait;
    assert(ms - last_thermal <= TEGRA124_LP_CHECK_MS);
    if (fault == SLOW_POLL || fault == SLOW_RUN || fault == NO_SLEEP || fault == LATE_WAKE) {
        assert(lp_running == lp_target && selections == 1 && ++polls <= 2);
        if (fault == SLOW_POLL)
            assert(wait == 40);
        if (fault == NO_SLEEP)
            assert(checks == 3);
        if (fault == LATE_WAKE)
            ms += 120;
        if (polls == 2 || fault == NO_SLEEP) lp_stop = BIT(LP_STOP_LEAVE);
        return;
    }
    if (fault == IRQ_ACTIVE) {
        /* Repeated 17 ms contention must not accumulate between scans. */
        assert(wait == (polls ? 133 : 150));
        assert(ms == 150 * (polls + 1));
        if (polls) assert(contention >= 18 && last_thermal == polls * 150);
        contention = 0;
        if (++polls == 100) lp_stop = BIT(LP_STOP_LEAVE);
        return;
    }
    if (fault == IRQ_DELAY && !polls)
        ms += 99;
    if (fault == LONG_TRIP) {
        assert(lp_running == 408000 && lp_target == 408000 && held == 850000);
        assert(latency == PM_QOS_DEFAULT_VALUE && !on && !exclusive);
        assert((*CAR(0x370) & 0x100ff) == 0x44 && !*CAR(0x374));
        *CAR(0x370) ^= 0x30000000;
        if (++polls == 10000) lp_stop = BIT(LP_STOP_LEAVE);
        return;
    }
    assert(++polls <= 3);
    assert(lp_running == lp_target && lp.rate == lp_running * 1000);
    assert(lp_running == (latency ? 408000 : 312000));
    if (fault == LATE_STOP) {
        ms += 110;
        request_stop();
    } else if (fault == BAD_IDLE)
        *CAR(0x370) ^= 1;
    else if (fault == BAD_RUN)
        *CAR(0x370) ^= 16;
    else if ((fault == STOP || (fault == DROP_IDDQ && steady)) && polls == 1)
        request_stop();
    else if (polls == 3 || (steady && polls == 2) || fault == STUCK)
        lp_stop = BIT(LP_STOP_LEAVE);
    else if (!steady && fault != LOST && fault != OVERHEAT)
        lp_target = lp_running == 408000 ? 312000 : 408000;
}
"""

SCENARIOS = r"""
static int lp_with_clocks(void)
{
    /* The initial deadline comes from cpu_off, before the G rail is removed. */
    last_thermal = ms;
    if (fault == PREPARE_LATE)
        ms += 201;
    if (fault == LATE_ENTRY)
        ms += 260;
    return lp_stay(last_thermal + TEGRA124_LP_CHECK_MS);
}
static int lp_with_core(void);
static int trip(enum fault f, unsigned khz)
{
    fault = f;
    delayed = false;
    contention = gpu_attempts = 0;
    pm_attempts = pm_probes = pm_memory = 0;
    client.power = (__typeof__(client.power)){};
    summary = f == IRQ_SUMMARY || f == IRQ_SUSPENDED;
    gd.lock.held = f == IRQ_ICC;
    ceiling = 408000;
    probes = guards = 0;
    polls = reads = changes = selections = ms = lookups = samples = votes = 0;
    if (f == BAD_CCF || f == SET_FAIL || f == IGNORED) {
        *CAR(0xe0) = 0x107401;
        x.rate = 696000000;
    }
    lp_stop = 0;
    lp_target = khz;
    assert(!lp_get_points(khz));
    int err = lp_with_core();
    parked();
    assert(!lp_running && !held && !exclusive && !on && !latency && !emc_locked);
    assert(*CAR(0x368) == 0x20008858 && !locked && !powered);
    assert(!gpc.pll_lock.held && !gd.sample_lock.held && !client.power.lock);
    assert(gd.lock.held == (f == IRQ_ICC));
    if (fault == DROP_OFF || fault == DROP_TIMEOUT || fault == DROP_IDDQ) {
        assert(err == -EUCLEAN && *CAR(0x518) == 0);
        assert(clk_pll_is_enabled(&x) == (fault != DROP_IDDQ));
        *CAR(0xe0) = 0x106801;
        *CAR(0x518) = 8;
    } else {
        assert(!clk_pll_is_enabled(&x) && *CAR(0x518) == 8);
    }
    return err;
}
static void recovery(enum fault f, unsigned expected, bool success)
{
    fault = f;
    attempts = stops = guards = samples = cpu_reads = last_thermal = polls = ms = 0;
    on_lp = cpu_started = false;
    fatal_error = 0;
    if (!setjmp(restart)) {
        assert(!lp_run());
        assert(success && !on_lp && cpu_started && !sensors.cpu_off && !sensors.lp_busy);
        assert(stops + 1 == attempts);
    } else {
        assert(!success && on_lp && !cpu_started && sensors.cpu_off && sensors.lp_busy);
        assert(stops == attempts);
        if (f != CPU_FAIL)
            assert(fatal_error == -ENODATA);
    }
    assert(attempts == expected);
    if (f == CPU_EDGE)
        assert(ms == 150 + 499);
    if (f == CPU_LOCK)
        assert(cpu_reads == 4);
    if (f == CPU_CODE || f == CPU_GROUP)
        assert(fallback == 150 + 500);
    if (f == CPU_READ)
        assert(fallback == 150 + 504);
    if (f == INNER_LOCK || f == FIRST_READ)
        assert(last_thermal == fallback + 110);
    if (f == VALID_CODE)
        assert(last_thermal == fallback + 498);
    if ((!success && f != CPU_FAIL) || f == OVERHEAT || !stops)
        assert(!last_thermal);
    sensors.cpu_off = true;
    sensors.lp_busy = cpu_started = on_lp = false;
}
static void sensor_limits(unsigned khz, bool keep_rate)
{
    steady = keep_rate;
    for (int f = INNER_LOCK; f <= EXACT_READ; f++) {
        int err = f <= STALE_LOCK ? -ETIMEDOUT : -ENODATA;
        assert(trip(f, khz) == err);
        assert(polls == 1 && selections == 1 && !last_thermal);
        assert(votes == !keep_rate);
        assert(samples == (f == INNER_LOCK || f == EXACT_LOCK || f == STALE_LOCK ? 1 : 2));
        if (f == LAST_CODE || f == LAST_READ)
            assert(ms == 654);
        if (f == EXACT_READ)
            assert(ms == 650);
    }
    assert(!trip(VALID_CODE, khz));
    assert(selections == (keep_rate ? 1 : 3));
    steady = false;
}
static void power_retry_limit(unsigned khz)
{
    /* A single confirmed PM transition cannot extend ordinary contention. */
    const enum pm_fault faults[] = {PM_BUSY, PM_HIGH, PM_ZERO};
    pm_start = 0;
    pm_duration = 1;
    for (unsigned i = 0; i < sizeof(faults)/sizeof(*faults); i++) {
        event = faults[i];
        pm_ready = 24;
        assert(!trip(PM_POLL, khz) && checks == 4 && pm_attempts == 26);
        pm_ready = 25;
        assert(trip(PM_POLL, khz) == -ETIMEDOUT && ms == 175 && pm_attempts == 25);
        /* The task due at 24 ms actually wakes at 80 ms. */
        pm_ready = 24;
        pm_wakeup = 80;
        assert(trip(PM_POLL, khz) == -ETIMEDOUT && ms == 230 && pm_attempts == 24);
        pm_wakeup = 0;
    }
    pm_ready = 0;
    event = PM_OK;
}
static void power_vote_gap(unsigned khz)
{
    /* The GPU wakes at 54 ms. A conflicting minimum or a lost request
     * from 60 to 90 ms clears before ACTMON becomes available at 113 ms. */
    pm_start = 0;
    pm_duration = 54;
    pm_irq = 113;
    for (int after = 0; after < 2; after++) {
        pm_irq_after = after;
        event = PM_OK;
        assert(!trip(PM_POLL, khz) && checks == 3 + after && ms == 300);
        for (event = PM_GAP_MIN; event <= PM_GAP_REQUEST; event++) {
            assert(trip(PM_POLL, khz) == -EIO && ms == 210 && polls == 1);
            assert(checks == 2 + after && reads == 2 + after);
            lp_gpu_qos.dev = &client;
        }
    }
    pm_irq_after = false;
    pm_irq = 0;
    event = PM_OK;
}
static void power_transitions(unsigned khz)
{
    /* A 54 ms resume began 7 ms before the check. Shift the 82 ms case
     * across the poll too, both with and without power/control's mutex. */
    for (int mutex = 0; mutex < 2; mutex++) {
        pm_mutex = mutex;
        power_retry_limit(khz);
        power_vote_gap(khz);
        const int durations[] = {54, 82};
        for (unsigned i = 0; i < sizeof(durations)/sizeof(*durations); i++) {
            pm_duration = durations[i];
            for (pm_start = 1 - pm_duration; pm_start <= 0; pm_start++) {
                assert(!trip(PM_POLL, khz));
                assert(ms == 300 && last_thermal == 150 && samples == 2 && polls == 2);
                assert(reads == 3 && checks == 4 && pm_memory == 2);
                assert(pm_probes == pm_duration + pm_start && pm_attempts == pm_probes + 2);
            }
        }
        pm_start = -7;
        pm_suspend = true;
        assert(!trip(PM_POLL, khz) && reads == 1 && checks == 4 && ms == 300);
        pm_suspend = false;
        for (event = PM_BUSY; event <= PM_LATE; event++) {
            int err = trip(PM_POLL, khz);
            assert(samples == 2 && polls == 1);
            if (event >= PM_STOP && event <= PM_DISABLED) {
                assert(ms == 182 && reads == 1);
                if (event <= PM_ZERO_TARGET) assert(err == -ECANCELED);
                else if (event == PM_VOTE) assert(err == -EAGAIN);
                else if (event == PM_DISABLED) assert(err == -EINVAL);
                else assert(err == -EIO);
            } else if (event == PM_STALE || event == PM_MARGIN || event == PM_LATE) {
                assert(err == -ETIMEDOUT);
            } else {
                assert(ms == 225);
                if (event == PM_LOST) assert(err == -ENODEV && reads == 1);
                else if (event == PM_BUSY || event == PM_HIGH || event == PM_ZERO || event == PM_AGAIN)
                    assert(err == -ETIMEDOUT);
                else assert(err == -EIO);
            }
            *CAR(0x50) = 0x80000011;
            gpu_drm.lost = false;
            lp_gpu_qos.dev = &client;
        }
        /* Cancel during an ACTMON probe or the first GPC read after PM.
         * A real driver failure takes priority over each stop reason. */
        for (cause = LEAVE; cause <= NEW_LEAVE; cause++) {
            int expected = cause == LEAVE || cause == NEW_LEAVE ? 0 : -ECANCELED;
            event = PM_CANCEL_WAIT;
            assert(trip(PM_POLL, khz) == expected && ms == 182 && reads == 1);
            lp_mode = LP_MODE_ALWAYS;
            event = PM_CANCEL_EMC;
            assert(trip(PM_POLL, khz) == -EIO && ms == 182 && reads == 1);
            lp_mode = LP_MODE_ALWAYS;
            event = PM_CANCEL;
            assert(trip(PM_POLL, khz) == expected && ms == 225 && reads == 2);
            lp_mode = LP_MODE_ALWAYS;
            event = PM_CANCEL_READ;
            assert(trip(PM_POLL, khz) == -EIO && ms == 225 && reads == 2);
            lp_mode = LP_MODE_ALWAYS;
        }
        cause = LEAVE;
        event = PM_OK;
    }
    /* The device mutex alone cannot extend the wait, even while suspended. */
    pm_start = pm_duration = 0;
    event = PM_BUSY;
    assert(trip(PM_POLL, khz) == -ETIMEDOUT && ms == 175 && reads == 1);
    pm_suspend = true;
    assert(trip(PM_POLL, khz) == -ETIMEDOUT && ms == 175 && reads == 1);
    pm_suspend = false;
    event = PM_OK;
    pm_start = -13;
    pm_duration = 82;
    /* A long ACTMON update and a GPU wake share one idle interval. */
    pm_irq = 113;
    assert(!trip(PM_POLL, khz) && ms == 300 && checks == 3 && reads == 3);
    pm_irq = 0;
    pm_before = 112;
    pm_delay = 6;
    pm_start = 105;
    pm_duration = 54;
    assert(trip(PM_POLL, khz) == -ETIMEDOUT && ms == 299 && reads == 1);
    pm_before = pm_delay = 0;
    assert(trip(PM_ENTRY, khz) == -ETIMEDOUT && ms == 25 && !selections && !reads);
    steady = false;
    assert(trip(PM_RATE, khz) == -ETIMEDOUT && ms == 175 && selections == 1);
    steady = true;
}

int main(void)
{
    lp = g = (struct clk){ &bridge, BRIDGE_RATE };
    *CAR(0x50) = 0x80000011;
    *CAR(0xa0) = 0x48000000;
    *CAR(0xa8) = 0x06070000;
    *CAR(0xac) = BIT(18);
    *CAR(0x368) = 0x20008858;
    *CAR(0x370) = 0x10000055;
    *CAR(0x518) = 8;
    *CAR(0x548) = *CAR(0x550) = 1;

    steady = true;
    assert(!trip(IRQ_ACTIVE, 408000) && polls == 100 && samples == 100);
    /* The probe missed. Complete the scan before waiting out a long IRQ. */
    assert(!trip(IRQ_SHARED, 408000) && samples == 2 && last_thermal == 156);
    assert(ms == 306 && reads == 3 && checks == 3);
    /* Summary holds the list lock or utilization holds the driver lock
     * across the 113 ms ACTMON update. The GPC itself remains available. */
    for (int f = IRQ_SUMMARY; f <= IRQ_SUSPENDED; f++) {
        assert(!trip(f, 408000) && ms == 300 && samples == 2 && checks == 3);
        assert(reads == (f == IRQ_SUSPENDED ? 0 : 3));
        irq_duration = 260;
        assert(trip(f, 408000) == -EBUSY && ms == 299 && samples == 2);
        assert(reads == (f == IRQ_SUSPENDED ? 0 : 2));
        gpu_stop = 10;
        assert(!trip(f, 408000) && ms == 160);
        gpu_stop = 0;
        irq_duration = 113;
    }
    for (int pll = 0; pll < 2; pll++) {
        busy_lock = pll ? &gpc.pll_lock : &gd.sample_lock;
        busy_ms = 24;
        assert(!trip(IRQ_CLOCK, 408000) && ms == 300 && reads == 3);
        busy_ms = 25;
        assert(trip(IRQ_CLOCK, 408000) == -ETIMEDOUT && ms == 175 && reads == 1);
        busy_ms = 260;
        gpu_stop = 10;
        assert(!trip(IRQ_CLOCK, 408000) && ms == 160 && gpu_attempts == 11);
        gpu_stop = 0;
        busy_lock = NULL;
    }
    assert(trip(IRQ_HIGH, 408000) == -ETIMEDOUT && ms == 175 && reads == 26);
    assert(trip(IRQ_ZERO, 408000) == -ETIMEDOUT && ms == 175 && reads == 26);
    assert(trip(IRQ_PM_DISABLED, 408000) == -EINVAL && ms == 150 && reads == 1);
    assert(trip(IRQ_PM_TRANSITION, 408000) == -ETIMEDOUT && ms == 299 && reads == 1);
    gd.off = true;
    assert(trip(STOP, 408000) == -ENODEV && !reads);
    gd.off = false;
    gd.resuming = true;
    assert(trip(STOP, 408000) == -ETIMEDOUT && !reads);
    gd.resuming = false;
    pll_disabled = true;
    assert(trip(STOP, 408000) == -ETIMEDOUT && !reads);
    pll_disabled = false;
    gpu_drm.sleeps_off = true;
    assert(trip(STOP, 408000) == -ENODEV && !reads);
    gpu_drm.sleeps_off = false;
    gpu_drm.lost = true;
    assert(trip(STOP, 408000) == -ENODEV && !reads);
    gpu_drm.lost = false;
    gpu_drm.unplugged = true;
    assert(trip(STOP, 408000) == -ENODEV && !reads);
    gpu_drm.unplugged = false;
    ops.prog = 0;
    assert(trip(STOP, 408000) == -EOPNOTSUPP && !reads);
    ops.prog = gk20a_clk_prog;
    profile.try_get_cur_freq = NULL;
    assert(trip(STOP, 408000) == -ENODEV && !reads);
    profile.try_get_cur_freq = gk20a_devfreq_try_get_cur_freq;
    /* One millisecond left on wakeup. Only success renews the interval. */
    assert(!trip(IRQ_DELAY, 408000) && samples == 2 && last_thermal == 249 && ms == 399);
    assert(trip(IRQ_STALE, 408000) == -ETIMEDOUT && samples == 2 && !last_thermal && ms == 250);
    assert(trip(IRQ_LATE, 408000) == -ETIMEDOUT && samples == 1 && !last_thermal && ms == 250);
    assert(trip(IRQ_TARGET, 408000) == -ECANCELED && ms == 151 && samples == 2);
    assert(!trip(IRQ_STOP, 408000) && ms == 151);
    assert(!trip(IRQ_SEEN_STOP, 408000) && samples == 1);
    assert(trip(IRQ_SCAN_TARGET, 408000) == -ECANCELED && samples == 2 && !contention);
    assert(!trip(IRQ_SCAN_STOP, 408000) && samples == 2 && !contention);
    assert(trip(IRQ_REVOKED, 408000) == -EAGAIN && samples == 1);
    assert(trip(IRQ_RELEASE, 408000) == -EAGAIN && samples == 2 && checks == 2);
    /* EMC became busy during the scan. Use the new deadline even then. */
    assert(!trip(IRQ_POST, 408000) && samples == 2 && last_thermal == 162 && ms == 312);
    assert(trip(IRQ_LIMIT, 408000) == -EBUSY && samples == 2 && checks == 2);
    assert(ms - last_thermal == TEGRA124_LP_CHECK_MS - LP_POLL_MARGIN_MS - 1);
    assert(trip(IRQ_BAD_GPU, 408000) == -EIO && ms == 150 && checks == 2);
    assert(trip(IRQ_LATE_GPU, 408000) == -EIO && ms == 263 && checks == 3);
    assert(!trip(EMC_ACTIVE, 408000) && polls == 2 && samples == 2 && contention == 3 && ms == 300);
    assert(trip(EMC_STUCK, 408000) == -EBUSY && samples == 2);
    assert(ms - last_thermal == TEGRA124_LP_CHECK_MS - LP_POLL_MARGIN_MS - 1);
    assert(trip(EMC_LATE, 408000) == -EBUSY && ms - last_thermal == 249);
    assert(!trip(EMC_STOP, 408000) && contention == 2 && ms == last_thermal + 1);
    assert(trip(EMC_OVERRUN, 408000) == -ETIMEDOUT && contention == 2 && samples == 2);
    assert(ms == last_thermal + TEGRA124_LP_CHECK_MS);
    assert(trip(EMC_CAP, 408000) == -ECANCELED && contention == 2);
    assert(trip(EMC_HOT, 408000) == -EIO && contention == 1);
    assert(trip(EMC_REF, 408000) == -EIO && contention == 2);
    *CAR(0x50) = 0x80000011;
    assert(trip(EMC_INVALID, 408000) == -EAGAIN && contention == 3);
    assert(trip(CORE_BUSY, 408000) == -EBUSY && ms == last_thermal);
    steady = false;

    assert(trip(PREPARE_BUSY, 408000) == -EBUSY && ms == LP_PREPARE_WAIT_MS - 1);
    assert(trip(PREPARE_LATE, 408000) == -EBUSY && ms == 201 && !selections);
    assert(trip(NO_EMC, 408000) == -EBUSY && !selections && !polls);
    assert(trip(LATE_EMC, 408000) == -ETIMEDOUT && !selections && !polls);
    assert(trip(LOST_EMC, 408000) == -ECANCELED && selections == 1 && !polls);
    assert(trip(MAX_AT_MUX, 408000) == -ECANCELED && selections == 1 && !polls);
    assert(!trip(STOP, 408000));
    assert(lp_get_point(312000, &lp_point));
    diagnostic = true;
    assert(lp_get_point(660000, &lp_point));
    voltage = 850000;
    assert(lp_get_point(408000, &lp_point));
    voltage = 950000;
    high.level = 0;
    assert(lp_get_point(408000, &lp_point));
    high.level = 850000;
    low.clk = &pllp;
    assert(lp_get_point(312000, &lp_point));
    low.clk = &half;
    recovery(CPU_OK, 1, true);
    recovery(CPU_EDGE, 1, true);
    recovery(CPU_LOCK, 2, true);
    recovery(CPU_CODE, 2, true);
    recovery(CPU_READ, 2, true);
    recovery(CPU_GROUP, 2, true);
    recovery(CPU_FAIL, 3, false);
    recovery(INNER_LOCK, 2, true);
    recovery(FIRST_READ, 2, true);
    recovery(OVERHEAT, 2, true);
    recovery(VALID_CODE, 2, true);
    recovery(STALE_LOCK, 1, false);
    recovery(LAST_CODE, 1, false);
    recovery(LAST_READ, 1, false);
    recovery(EXACT_READ, 1, false);
    const unsigned rates[] = {312000, 408000};
    for (unsigned i = 0; i < sizeof(rates)/sizeof(*rates); i++) {
        unsigned khz = rates[i];
        steady = true;
        power_transitions(khz);
        /* Same outcome in the idle wait and during the ACTMON retry. */
        for (cause = LEAVE; cause <= NEW_LEAVE; cause++) {
            int expected = cause == LEAVE || cause == NEW_LEAVE ? 0 : -ECANCELED;
            assert(trip(STOP, khz) == expected && polls == 1);
            lp_mode = LP_MODE_ALWAYS;
            assert(trip(IRQ_STOP, khz) == expected && ms == 151);
            lp_mode = LP_MODE_ALWAYS;

            /* Cross the same deadline in the wait or returning to OUT4. */
            assert(trip(LATE_STOP, khz) == -ETIMEDOUT && ms == 260);
            lp_mode = LP_MODE_ALWAYS;
            park_delay = 99;
            assert(trip(STOP, khz) == expected && ms == 249);
            lp_mode = LP_MODE_ALWAYS;
            park_delay = 100;
            assert(trip(STOP, khz) == -ETIMEDOUT && ms == 250);
            lp_mode = LP_MODE_ALWAYS;
            park_delay = 110;
            assert(trip(STOP, khz) == -ETIMEDOUT && ms == 260);
            lp_mode = LP_MODE_ALWAYS;
            if (khz == 312000) {
                /* A failed PLLX shutdown takes priority even when late. */
                assert(trip(DROP_IDDQ, khz) == -EUCLEAN && ms == 260);
                lp_mode = LP_MODE_ALWAYS;
            }
            park_delay = 0;
        }
        /* A missed deadline also outranks a retryable ACTMON veto. */
        cause = LEAVE;
        park_delay = 110;
        assert(trip(IRQ_REVOKED, khz) == -ETIMEDOUT && ms == 260);
        assert(trip(BAD_RUN, khz) == -EIO && ms == 260);
        park_delay = 0;

        /* The wait condition saw zero before a fresh request replaced it. */
        cause = TRANSIENT_ZERO;
        assert(trip(STOP, khz) == -ECANCELED && polls == 1);
        cause = LEAVE;
        for (int f = IRQ_CANCEL; f <= IRQ_CANCEL_POST; ++f)
            for (cancel_reason = 0; cancel_reason < 3; cancel_reason++)
                for (cancel_at = 1; cancel_at < TEGRA124_LP_CHECK_MS - LP_POLL_MARGIN_MS; cancel_at++) {
                    int expected = cancel_reason == 0 ? 0 : -ECANCELED;
                    assert(trip(f, khz) == expected && ms == last_thermal + cancel_at);
                    assert(samples == 2 && selections == 1 && checks == 2);
                }
        steady = false;
        assert(trip(LAST_STATE, khz) == -EIO && probes == 3 && !selections && !polls);
        assert(trip(LAST_PLLP, khz) == -EIO && probes == 3 && !selections && !polls);
        assert(trip(MUX_FAIL, khz) == -EIO && selections == 1 && !polls);
        sensor_limits(khz, false);
        sensor_limits(khz, true);
        assert(!trip(LOOKUP, khz) && lookups == 2 && selections == 3);
        assert(trip(LATE_ENTRY, khz) == -ETIMEDOUT && !samples && !selections);
        for (int f = LATE_QOS; f <= LATE_LOCK; ++f) {
            assert(trip(f, khz) == -ETIMEDOUT);
            assert(samples == 1 && selections == 1 && polls == 1);
            assert(votes == (f >= LATE_VOTE));
        }
        assert(!trip(SUPERSEDE, khz) && votes == 3 && selections == 3);
        assert(!trip(SUPERSEDE_EMC, khz) && votes == 3 && selections == 3);
        assert(trip(SUPERSEDE_LATE, khz) == -ETIMEDOUT && selections == 1);
        assert(!trip(SUPERSEDE_LEAVE, khz) && votes == 1 && selections == 1);
        assert(trip(SUPERSEDE_ERROR, khz) == -ECANCELED && selections == 1);
        assert(trip(SUPERSEDE_DRIVER, khz) == -ECANCELED && selections == 1);
        assert(!trip(CANCEL_PARK, khz) && !votes && samples == 1);
        assert(!trip(CANCEL_VOTE, khz) && votes == 1 && samples == 1);
        assert(trip(LATE_CANCEL, khz) == -ETIMEDOUT && samples == 1);
        assert(trip(LATE_STOP, khz) == -ETIMEDOUT && samples == 1);
        assert(trip(SLOW_CORE, khz) == -ETIMEDOUT && !selections && !polls && !reads);
        assert(trip(LATE_GPU, khz) == -ETIMEDOUT && !selections && !polls);
        assert(trip(RETRY_GPU, khz) == -ETIMEDOUT && !selections && reads == 10);
        assert(ms - last_thermal == TEGRA124_LP_CHECK_MS);
        assert(trip(LATE_MUX, khz) == -ETIMEDOUT && selections == 1 && !polls);
        assert(trip(LATE_WAKE, khz) == -ETIMEDOUT && polls == 1);
        assert(trip(SLOW_RUN, khz) == -ETIMEDOUT && polls == 1);
        assert(!trip(SLOW_POLL, khz) && polls == 2);
        assert(!trip(NO_SLEEP, khz) && polls == 1);
    }
    assert(trip(LATE_X, 408000) == -ETIMEDOUT && samples == 1 && selections == 1);
    assert(trip(LATE_ENABLE, 408000) == -ETIMEDOUT && samples == 1 && selections == 1);
    assert(trip(LATE_ENABLE, 312000) == -ETIMEDOUT && !samples && !selections);
    assert(!trip(LONG_TRIP, 408000) && polls == 10000);
    lp_mode = LP_MODE_AUTO;
    assert(!trip(LONG_TRIP, 408000) && polls == 1);
    lp_mode = LP_MODE_ALWAYS;
    assert(!trip(SLEEPING, 408000) && !reads);
    unsigned before = rewrites;
    assert(!trip(STOP, 312000) && rewrites == before + 1);
    *CAR(0xe0) = 0x107401; /* Different divisors after LP0, same CCF rate. */
    assert(!trip(STOP, 312000) && rewrites == before + 2);
    assert(!trip(OK, 408000) && polls == 3);
    assert(trip(DROP_G, 408000) == -EIO && selections == 1);
    client.driver = 0;
    assert(trip(STOP, 408000) == -ENODEV && !selections && !reads);
    client.driver = 1;
    client.driver_data = NULL;
    assert(trip(STOP, 408000) == -ENODEV && !selections && !reads);
    client.driver_data = &gpu_drm;
    assert(trip(GPU_CHANGE, 408000) == -EIO && selections == 1);
    assert(trip(GPU_WAIT, 408000) == -EIO && selections == 1);
    assert(trip(GPU_HIGH, 408000) == -ETIMEDOUT && reads > 1 && !selections);
    assert(trip(GPU_LATE, 408000) == -ETIMEDOUT && !selections);
    assert(trip(DROP_OFF, 408000) == -EUCLEAN && selections == 2);
    assert(trip(DROP_TIMEOUT, 312000) == -EUCLEAN && !selections);
    assert(trip(DROP_IDDQ, 312000) == -EUCLEAN && selections == 1);
    *CAR(0x370) = 0x20000055;
    assert(!trip(OK, 312000) && polls == 3);

    const unsigned bad[][2] = {
        {0x50, BIT(26)}, {0x548, 1}, {0x550, 1}, {0x550, 4}, {0x550, 16},
        {0x550, 64}, {0x514, 1}, {0x514, 2}, {0x514, 16}, {0x518, 8},
        {0xe4, BIT(29)}, {0xe0, BIT(31)}, {0xe0, BIT(30)}, {0xe0, BIT(29)},
        {0x370, BIT(11)}, {0x370, BIT(16)}, {0x370, BIT(24)}, {0x374, 1}, {0xa8, BIT(24)}
    };
    for (unsigned i = 0; i < sizeof(bad)/sizeof(*bad); ++i) {
        *CAR(bad[i][0]) ^= bad[i][1];
        assert(tegra124_cclk_lp_prepare(&half, 312000000, ms + 250));
        assert(!exclusive && !on);
        *CAR(bad[i][0]) ^= bad[i][1];
    }
    for (int f = BUSY; f < STUCK; f++) {
        if (f == STOP)
            continue;
        if (f == CANCEL) {
            assert(trip(f, 312000) == LP_WITHDRAWN && !selections && !polls);
            continue;
        }
        assert(trip(f, f == LOWER ? 408000 : 312000) < 0);
        if (f == BAD_CCF) {
            assert(trip(STOP, 312000) < 0 && !selections);
            half.rate = x.rate / 2;
        }
        assert(!trip(STOP, 312000));
    }
    if (!setjmp(restart)) {
        trip(STUCK, 312000);
        assert(false);
    }
    assert(held == 800000 && exclusive && on && lp.parent == &half);
    return 0;
}
"""


class LpRate(unittest.TestCase):
    def test_gpc_writers(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        nouveau = self.kernel / "drivers/gpu/drm/nouveau/nvkm/subdev/clk"
        gpu = (nouveau / "gk20a_devfreq.c").read_text()
        clock = (nouveau / "gk20a.c").read_text()
        guard = "guard(mutex)(&gdevfreq->sample_lock);"
        status = functions(gpu, "gk20a_devfreq_get_dev_status")
        self.assertIn("gk20a_emc_vote(", status)
        self.assertNotIn("sample_lock", status)
        target = functions(gpu, "gk20a_devfreq_target")
        self.assertLess(target.index(guard), target.index("nvkm_clk_ustate_both("))
        suspend = functions(gpu, "gk20a_devfreq_suspend")
        self.assertLess(suspend.index("gk20a_emc_vote("), suspend.index(guard))
        for name in ("stop", "suspend", "resume"):
            routine = functions(gpu, "gk20a_devfreq_" + name)
            for write in re.finditer(r"gdevfreq->(?:off|resuming) = ", routine):
                scope = routine[:write.start()].rsplit("}", 1)[-1]
                self.assertIn(guard, scope)
                self.assertLess(scope.index("&gdevfreq->lock"), scope.index(guard))
        for name, first in (("prog", "gk20a_pllg_program_mnp_slide("),
                            ("fini", "gk20a_pllg_is_enabled(")):
            start = clock.index("\ngk20a_clk_" + name + "(")
            routine = clock[start:clock.index("\n}", start)]
            self.assertLess(routine.index("guard(mutex)(&clk->pll_lock);"), routine.index(first))

    def test_transitions(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        arm = self.kernel / "arch/arm/mach-tegra"
        car = (arm / "cclk-tegra124.c").read_text()
        cluster = (arm / "cluster-tegra124.c").read_text()
        clocks = self.kernel / "drivers/clk/tegra"
        provider = (clocks / "clk-tegra124.c").read_text()
        pll = (clocks / "clk-pll.c").read_text()
        therm = (self.kernel / "drivers/thermal/tegra/soctherm.c").read_text()
        limits = (self.kernel / "include/soc/tegra/thermal.h").read_text()
        self.assertIn("pll_x_params.flags |= TEGRA_PLL_REQUIRE_LOCK | TEGRA_PLLX_T124;", provider)
        nouveau = self.kernel / "drivers/gpu/drm/nouveau/nvkm/subdev/clk"
        gpu = (nouveau / "gk20a_devfreq.c").read_text()
        header = (nouveau / "gk20a.h").read_text()
        devfreq = (self.kernel / "drivers/devfreq/devfreq.c").read_text()
        start = devfreq.index("struct devfreq *devm_devfreq_get_by_device(")
        lookup = devfreq[start:devfreq.index("\n}", start) + 2] + "\n"
        code = (COMMON + defines(limits, "TEGRA124_LP_.*?") +
                defines(provider, "PLLX_.*?|PLL_BASE_LOCK|PLL_MISC_LOCK_ENABLE|"
                                 "T124_OSC_.*?|T124_PLLX_.*?") +
                functions(provider, "tegra124_pllx_sw_control", "tegra124_lp_ref_valid",
                          "tegra124_pllx_matches") +
                car[car.index("#define CAR_PLLP_BASE"):car.index("static const char * const cclk_name")] +
                cluster[cluster.index("enum lp_mode"):cluster.index("#define LP_WITHDRAWN")] +
                CLOCKS + functions(pll, "_clk_pll_set_iddq", "_clk_pll_disable", "clk_pll_enable",
                                   "tegra124_pllx_rewrite") +
                functions(provider, "tegra124_pllx_stage", "tegra124_pllx_unstage") +
                functions(car, "cclk_bridge_ok", "cclk_idle_source_ok", "cclk_g_runs_on",
                          "cclk_put_one") +
                car[car.index("static bool cclk_matches"):car.index("/* The clock driver restores")] +
                defines(cluster, "LP_.*?") +
                cluster[cluster.index("struct lp_point {"):cluster.index("static struct device *lp_core")] +
                POLICY + defines(header, "GK20A_CLK_GPC_MDIV") +
                functions(gpu, "gk20a_devfreq_is_off", "gk20a_devfreq_try_get_cur_freq") +
                GPU + lookup + functions(therm, "soctherm_lp_wait", "tegra124_soctherm_lp_check",
                                   "soctherm_wait_cpu", "tegra124_soctherm_cpu_on") +
                functions(cluster, "lp_stop_reason", "lp_get_point", "lp_get_points",
                          "lp_gpu_limits", "lp_gpu_pm", "lp_gpu_sample",
                          "lp_guard_status", "lp_gpu_status", "lp_gpu_check", "lp_memory_check", "lp_guard",
                          "lp_park", "lp_step", "lp_select", "lp_set_rate",
                          "lp_retry", "lp_wake", "lp_stay", "lp_sensors_on", "lp_run") +
                SCENARIOS + functions(cluster, "lp_unwind", "lp_with_core"))
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "lp"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-x", "c",
                            "-", "-o", binary], input=code, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LpRate.kernel = Path(sys.argv.pop(1))
    unittest.main()
