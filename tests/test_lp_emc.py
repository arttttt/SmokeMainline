# SPDX-License-Identifier: GPL-2.0-only
"""Run the applied ACTMON governor and CPU handoff with simulated OPP and EMC."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def functions(src, *names):
    result = ""
    for name in names:
        start = re.search(r"^[a-z_ ]+ " + name + r"\(", src, re.M).start()
        result += src[start:src.index("\n}", start) + 2] + "\n"
    return result


COMMON = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <limits.h>
#include <pthread.h>
#include <stddef.h>
typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64;
#define U32_MAX UINT32_MAX
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define do_div(v,d) ((v) /= (d))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define min_t(t,a,b) min((t)(a), (t)(b))
#define max(a,b) ((a) > (b) ? (a) : (b))
#define clamp(x,l,h) min(max(x,l),h)
#define BIT(i) (1U << (i))
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v,x) ((v) = (x))
#define mutex_lock(p) ((void)lock(p))
#define mutex_unlock(p) assert((*(p))-- == 1)
#define mutex_trylock(p) (!*(p) && lock(p))
#define DECLARE_WAIT_QUEUE_HEAD(q) int q
#define wake_up_all(q) ((void)(q))
static void finish_trip(void);
#define wait_event(q,c) do { if (!(c)) finish_trip(); assert(c); } while (0)
#define smp_load_acquire(p) (*(p))
#define atomic_read(p) (*(p))
#define DEFINE_MUTEX(n) int n
#define lockdep_assert_held(p) assert(*(p))
static int *lock(int *p) { assert(!(*p)++); return p; }
static void unlock(int **p) { assert((*(*p))-- == 1); }
#define guard_at(n) int *held##n __attribute__((cleanup(unlock))) = lock
#define unique(n) guard_at(n)
#define guard(type) unique(__LINE__)
#define __iomem
struct mutex { int dummy; };
struct notifier_block { int dummy; };
struct delayed_work { int dummy; };
struct device { s32 qos[2]; } act;
#define DEV_PM_QOS_MIN_FREQUENCY 0
#define DEV_PM_QOS_MAX_FREQUENCY 1
#define PM_QOS_MAX_FREQUENCY_DEFAULT_VALUE INT_MAX
#define dev_pm_qos_read_value(d,i) ((d)->qos[i])
#define HZ_PER_KHZ 1000UL
#define DEVFREQ_FLAG_LEAST_UPPER_BOUND 1
struct devfreq_dev_status { void *private_data; };
struct devfreq {
    int lock, suspend_count;
    struct { struct device *parent; } dev;
    struct profile { unsigned polling_ms; } *profile;
    struct governor { int (*get_target_freq)(struct devfreq *, unsigned long *); } *governor;
    struct devfreq_dev_status last_status;
    unsigned long previous_freq, scaling_min_freq, scaling_max_freq, *freq_table, max_state;
};
static unsigned published = 204000;
#define cpufreq_quick_get(i) published
#define devfreq_update_stats(df) 0
static unsigned long rates[] = {12750000, 20400000, 40800000, 68000000, 102000000,
    204000000, 264000000, 300000000, 348000000, 396000000, 528000000,
    600000000, 792000000, 924000000, 1200000000};
static struct devfreq df;
#define dev_get_drvdata(dev) (&tg)
static unsigned irq;
#define device_readl(d,r) ((r) == ACTMON_DEV_INTR_STATUS ? irq : 0U)
#define device_writel(d,v,r) ((void)(v))
#define tegra_devfreq_update_avg_wmark(t,d) ((void)0)
struct clk;
static struct tegra_emc {
    struct clk *clk;
    struct {
        int apply_rate, rate_error, rate_lock;
        struct { unsigned long min_rate; } requested_rate[1];
    } reqs;
    struct { unsigned long rate; } last_timing;
    unsigned long core_uv;
} mem, *lp0_emc = &mem;
#define TEGRA_EMC_RATE_ICC 0
enum failure { OK, OPP, NO_ICC, LOW_CLOCK, CAR, DLL, CORE, LATE_CAP, LATE_MIN };
static enum failure fault;
static unsigned long live, other;
static unsigned rejected, writes, reads;
static _Thread_local bool timed;
static bool fail_once, race;
static void pause_transition(void);
#define clk_get_rate(c) (assert(!timed), live)
typedef uint8_t u8;
struct emc_timing {
    unsigned long rate, parent_rate, parent_rate_actual;
    unsigned parent_index, ram_code;
};
struct tegra_clk_emc {
    int num_timings, check_route;
    struct emc_timing timings[1];
} hw = {1,1,{{68000000,408000000,408000000,2,0}}};
static u32 source = (2U << 29) | 10;
static bool pll_locked = true;
#define IS_ENABLED(config) 1
#define container_of(p,type,member) (&hw)
#define tegra_read_ram_code() 0
#define readl(p) (assert(timed && df.lock && mem.reqs.rate_lock), fault == CAR ? 0U : source)
#define tegra124_emc_parent_ready(index,hz) (pll_locked && (index) == 2 && (hz) == 408000000)
#define CLK_SOURCE_EMC_EMC_2X_CLK_DIVISOR_MASK 0xff
#define CLK_SOURCE_EMC_EMC_2X_CLK_SRC_SHIFT 29
#define clk_round_rate(c,hz) round_emc(hz)
static long round_emc(unsigned long hz)
{
    assert(!timed);
    return hz == 264000000 ? 300000000 : hz == 348000000 ? 396000000 : hz;
}
#define tegra124_clk_emc_matches(c,hz,state) (fault != CAR)
#define emc_check_ready(e,t) (fault == DLL ? -EIO : 0)
#define tegra124_emc_opp_uv(dev,hz) 800000
static int tegra124_pmc_core_confirm(unsigned uv)
{
    if (timed) {
        assert(!mem.reqs.rate_lock && !df.lock && uv == 1010000);
        return fault == CORE ? -EIO : 0;
    }
    assert(mem.reqs.rate_lock && df.lock && uv == 800000);
    reads++;
    if (fault == LATE_CAP) act.qos[1] = 40800;
    if (fault == LATE_MIN) act.qos[0] = 204000;
    return fault == CORE ? -EIO : 0;
}
struct dev_pm_opp { unsigned long rate; } opp;
#define IS_ERR(v) (!(v))
#define PTR_ERR(v) (-ERANGE)
#define dev_err(...) ((void)0)
#define dev_err_ratelimited(...) ((void)0)
#define dev_pm_opp_put(o) ((void)0)
static struct dev_pm_opp *devfreq_recommended_opp(struct device *d, unsigned long *hz, u32 flags)
{
    unsigned i = 0;
    while (i + 1 < ARRAY_SIZE(rates) && rates[i] < *hz) i++;
    if (flags && rates[i] > *hz && i) i--;
    opp.rate = *hz = rates[i];
    return &opp;
}
#define dev_pm_opp_find_freq_floor(d,hz) devfreq_recommended_opp(d,hz,1)
static int dev_pm_opp_set_opp(struct device *d, struct dev_pm_opp *o)
{
    assert(!timed && df.lock);
    writes++;
    if (race) pause_transition();
    if (fail_once) { fail_once = false; return -EIO; }
    if (fault == OPP) return -EIO;
    mem.reqs.requested_rate[0].min_rate = fault == NO_ICC ? 0 : o->rate;
    mem.last_timing.rate = live = fault == LOW_CLOCK ? rates[0] : max(other, (unsigned long)round_emc(o->rate));
    return 0;
}
"""

TARGET = r"""
static int devfreq_set_target(struct devfreq *df, unsigned long hz, u32 flags)
{
    int ret = tegra_devfreq_target(df->dev.parent, &hz, flags);
    if (!ret) df->previous_freq = hz;
    return ret;
}
#define update_devfreq(d) devfreq_update_target(d,0)
"""

IRQ = r"""
typedef int irqreturn_t;
#define IRQ_HANDLED 1
#define IRQ_NONE 0
#define actmon_readl(t,r) ((t)->devices[MCCPU].config->irq_mask)
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static pthread_t worker;
static bool updating, finish, emc_only;
static void pause_transition(void)
{
    assert(df.lock == !emc_only);
    mutex_lock(&mem.reqs.rate_lock);
    pthread_mutex_lock(&gate);
    updating = true;
    pthread_cond_signal(&changed);
    while (!finish)
        pthread_cond_wait(&changed,&gate);
    pthread_mutex_unlock(&gate);
    if (emc_only)
        mem.core_uv = 1010000;
    mutex_unlock(&mem.reqs.rate_lock);
}
"""

POLL = r"""
static void *run_transition(void *data)
{
    if (emc_only)
        pause_transition();
    else
        assert(actmon_thread_isr(100, data) == IRQ_HANDLED);
    return NULL;
}
static void start_transition(void)
{
    updating = finish = false;
    assert(!pthread_create(&worker,NULL,run_transition,&tg));
    pthread_mutex_lock(&gate);
    while (!updating)
        pthread_cond_wait(&changed,&gate);
    pthread_mutex_unlock(&gate);
    assert(df.lock == !emc_only && mem.reqs.rate_lock && !actmon_lock);
}
static void finish_transition(void)
{
    assert(!actmon_lock && df.lock == !emc_only);
    pthread_mutex_lock(&gate);
    finish = true;
    pthread_cond_signal(&changed);
    pthread_mutex_unlock(&gate);
    assert(!pthread_join(worker,NULL));
}
typedef long long ktime_t;
static ktime_t now, release_at;
static unsigned scans, gpu_checks;
static bool start_in_scan;
static struct { unsigned uv, khz; } lp_point = {950000,408000};
#define lp_running 408000
#define lp_target 408000
#define lp_mode 1
#define LP_MODE_OFF 0
#define LP_WITHDRAWN 1
#define lp_stop_reason() 0
#define tegra124_cpufreq_lp_allowed(khz) true
#define tegra124_cpu_therm_control_pending() false
#define tegra124_lp_ref_valid() true
#define ktime_get() now
#define ktime_add_ms(t,d) ((t)+(d))
#define ktime_ms_delta(t,b) ((t)-(b))
#define ktime_before(t,end) ((t)<(end))
#define ktime_sub_ms(t,d) ((t)-(d))
#define ktime_sub(t,d) ((t)-(d))
static void sleep_retry(void)
{
    assert(scans == 1 && race && !finish && !actmon_lock);
    if (++now == release_at)
        finish_transition();
}
#define usleep_range(lo,hi) sleep_retry()
static int tegra124_soctherm_lp_check(bool starting, ktime_t *deadline)
{
    assert(!starting && now < *deadline && !actmon_lock && !scans++);
    if (start_in_scan)
        start_transition();
    if (race)
        assert(updating && !finish && df.lock == !emc_only && mem.reqs.rate_lock);
    *deadline = ++now + 250;
    return 0;
}
#define tegra124_cclk_lp_valid(p,hz) true
static struct { struct device *dev; } lp_gpu_qos = {&act};
#define lp_gpu_limits(dev) ((dev) == &act)
static int lp_gpu_check(ktime_t deadline, ktime_t end, bool *waited)
{
    assert(scans && now < deadline && !actmon_lock);
    gpu_checks++;
    return 0;
}
"""

CASES = r"""
static int poll_memory(unsigned duration)
{
    ktime_t deadline = 2, delay = -1;
    now = scans = gpu_checks = 0;
    release_at = duration + 1;
    int err = lp_guard(false, &deadline, &delay);

    assert(scans == 1 && !delay && now == release_at && deadline == 251);
    assert(gpu_checks == !!duration + !err);
    return err;
}
static void delayed_update(void)
{
    guard(mutex)(&df.lock);
    assert(!update_devfreq(&df));
}
static void first_burst(void)
{
    irq = ACTMON_DEV_INTR_CONSECUTIVE_UPPER;
    assert(actmon_thread_isr(100,&tg) == IRQ_HANDLED);
    assert(tg.devices[MCCPU].boost_freq == 16000);
    assert(tg.devices[MCCPU].target_freq == 68000 && live == 68000000);
}
static void finish_decay(void)
{
    /* The first lower watermark already took the boost below the LP floor. */
    const unsigned remaining[] = {23040, 9216, 0};
    assert(irq == ACTMON_DEV_INTR_CONSECUTIVE_LOWER);
    assert(tg.devices[MCCPU].boost_freq == 57600 && live == 68000000);
    for (unsigned i = 0; i < ARRAY_SIZE(remaining); i++) {
        assert(actmon_thread_isr(100,&tg) == IRQ_HANDLED);
        assert(tg.devices[MCCPU].boost_freq == remaining[i] && live == 68000000);
    }
}
static void leave(void)
{
    assert(df.lock);
    rejected++;
}
static void finish_trip(void)
{
    assert(!df.lock && !actmon_lock && tg.detaching && tg.trip_khz && !tg.leave);
    assert(tegra124_actmon_lock(408000,true) == -EAGAIN);
    assert(tegra124_actmon_lock(1326000,false) == -EAGAIN);
    assert(tegra124_actmon_prepare(408000,leave) == -EAGAIN);
    assert(!tegra124_actmon_release() && live == rates[0]);
}
static int replay(unsigned khz)
{
    int ret = tegra124_actmon_lock(khz,false);
    if (!ret) {
        assert(actmon_lock && df.lock && mem.reqs.rate_lock);
        assert(tegra124_actmon_unlock());
    }
    return ret;
}
int main(void)
{
    struct profile profile = {ACTMON_SAMPLING_PERIOD};
    struct governor gov = {tegra_governor_get_target};
    df = (struct devfreq){.dev.parent=&act, .governor=&gov, .profile=&profile,
        .freq_table=rates, .max_state=ARRAY_SIZE(rates), .scaling_min_freq=rates[0],
        .scaling_max_freq=924000000, .last_status.private_data=&tg};
    tg.devfreq = &df;
    tg.max_freq = 924000;
    published = 500000;
    tg.soc = &tegra30_soc;
    assert(actmon_cpu_floor(&tg) == 200000);
    tg.soc = &tegra114_soc;
    assert(actmon_cpu_floor(&tg) == 200000);
    published = 204000;
    tg.soc = &tegra124_soc;
    tg.lp_cluster = true;
    for (unsigned i=0; i<2; i++) tg.devices[i].config = tg.soc->configs+i;
    act.qos[1] = INT_MAX;
    mem.reqs.apply_rate = 1;
    mem.core_uv = 800000;
    assert(tegra124_actmon_prepare(408000,leave) == -ENODEV);
    cpu_actmon = &tg;
    assert(tegra124_actmon_prepare(408000,leave) == -EAGAIN);
    tg.started = true;
    assert(tegra124_actmon_prepare(408000,leave) == -EAGAIN);
    tegra_actmon_monitoring(&tg,true);
    for (unsigned i=0; i<3; i++) {
        assert(!tegra124_actmon_prepare(312000,leave) && live == 68000000);
        delayed_update(); /* A stale POSTCHANGE for parked G. */
        assert(live == 68000000 && !tegra124_actmon_lp_check(312000,NULL));
        timed = true;
        unsigned before = writes, confirmations = reads;
        assert(!tegra124_actmon_lock(408000,true) && live == 68000000);
        assert(actmon_lock && df.lock && mem.reqs.rate_lock);
        assert(tegra124_actmon_unlock() && writes == before && reads == confirmations);
        timed = false;
        assert(tegra124_actmon_lp_check(312000,NULL) == -EAGAIN);
        first_burst();
        /* The second boost reaches 144 MHz and rounds up to the 204 MHz OPP. */
        assert(actmon_thread_isr(100,&tg) == IRQ_HANDLED);
        assert(tg.devices[MCCPU].boost_freq == 144000);
        assert(tg.devices[MCCPU].target_freq == 144000 && live == 204000000);
        act.qos[1] = 102000;
        delayed_update();
        assert(live == 102000000);
        irq = ACTMON_DEV_INTR_CONSECUTIVE_LOWER;
        assert(actmon_thread_isr(100,&tg) == IRQ_HANDLED);
        finish_decay();
        act.qos[1] = INT_MAX;
        assert(!replay(1326000) && live == 792000000);
        delayed_update();
        assert(live == 792000000);
        published = 1326000;
        assert(!tegra124_actmon_release() && !tg.trip_khz && live == 792000000);
        published = 204000;
        delayed_update();
        assert(live == rates[0]);
    }
    assert(!tegra124_actmon_prepare(408000,leave));
    first_burst();
    timed = true;
    mem.core_uv = 1010000;
    for (unsigned i = 0; i < 2; i++) {
        /* Race the two checks either side of the sensor poll. */
        irq = i ? ACTMON_DEV_INTR_CONSECUTIVE_LOWER : ACTMON_DEV_INTR_CONSECUTIVE_UPPER;
        race = true;
        start_in_scan = i != 0;
        unsigned before = writes;
        if (!start_in_scan) {
            start_transition();
            assert(tegra124_actmon_lp_check(408000,NULL) == -EBUSY);
            unsigned uv;
            assert(tegra124_emc_lp_voltage(&uv) == -EBUSY);
        }
        assert(!poll_memory(i ? 18 : 113));
        assert(finish && !rejected && writes == before+1 && !df.lock && !mem.reqs.rate_lock);
        start_in_scan = false;
        assert(live == (i ? 68000000 : 204000000));
        race = false;
    }
    timed = false;
    finish_decay();
    timed = true;
    /* An independent EMC client can change CORE after the first sample. */
    mem.core_uv = 800000;
    race = emc_only = true;
    start_transition();
    assert(!tegra124_actmon_lp_check(408000,NULL) && !finish);
    assert(!poll_memory(113) && finish);
    race = emc_only = false;
    assert(!poll_memory(0));
    fault = CORE;
    assert(poll_memory(0) == -EIO);
    fault = OK;
    mem.core_uv = 800000;
    lp_point.uv = 1010000;
    assert(!poll_memory(0));
    mem.reqs.rate_error = -EBUSY;
    assert(poll_memory(0) == -EIO);
    mem.reqs.rate_error = 0;
    mem.core_uv = 0;
    assert(poll_memory(0) == -EIO);
    mem.core_uv = 800000;
    for (unsigned i=0; i<3; i++) {
        int *l = i == 0 ? &actmon_lock : i == 1 ? &df.lock : &mem.reqs.rate_lock;
        *l = 1;
        unsigned uv;
        assert(tegra124_actmon_lp_check(408000,&uv) == -EBUSY);
        assert(tegra124_actmon_lock(408000,true) == -EBUSY);
        *l = 0;
        assert(!df.lock && !actmon_lock && !mem.reqs.rate_lock);
    }
    pll_locked = false;
    assert(tegra124_actmon_lock(408000,true) == -EIO);
    pll_locked = true;
    source++;
    assert(tegra124_actmon_lock(408000,true) == -EIO);
    source--;
    hw.check_route = 0;
    assert(tegra124_actmon_lock(408000,true) == -EIO);
    hw.check_route = 1;
    fault = CAR;
    assert(tegra124_actmon_lock(408000,true) == -EIO);
    fault = OK;
    act.qos[1] = 40800; /* aggregate changed before notifier */
    assert(tegra124_actmon_lock(408000,true) == -ERANGE);
    timed = false;
    delayed_update();
    assert(rejected == 1 && live == 40800000 && tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    act.qos[1] = INT_MAX;
    delayed_update();
    assert(tegra124_actmon_lock(408000,true) == -EAGAIN);
    assert(!tegra124_actmon_release());
    assert(!tegra124_actmon_prepare(408000,leave));
    timed = true;
    assert(!tegra124_actmon_lock(408000,true));
    act.qos[1] = 40800; /* notifier waits for the mux */
    assert(live == 68000000 && df.lock && mem.reqs.rate_lock);
    assert(!tegra124_actmon_unlock() && rejected == 2);
    timed = false;
    act.qos[1] = INT_MAX;
    assert(!tegra124_actmon_release());
    assert(!tegra124_actmon_prepare(408000,leave));
    assert(!tegra124_actmon_lock(1326000,false));
    act.qos[1] = 40800;
    assert(live == 792000000 && !tegra124_actmon_unlock());
    assert(!tegra124_actmon_release());
    for (unsigned i=0; i<2; i++) {
        act.qos[0] = act.qos[1] = i ? 348000 : 264000;
        assert(tegra124_actmon_prepare(408000,leave) == -ERANGE);
        assert(live == (i ? 300000000 : 204000000));
        assert(!tegra124_actmon_release());
    }
    act.qos[1] = INT_MAX;
    act.qos[0] = 102000;
    assert(!tegra124_actmon_prepare(408000,leave) && live == 102000000);
    assert(!tegra124_actmon_release() && live == 102000000);
    other = 792000000;
    act.qos[1] = 68000;
    assert(tegra124_actmon_prepare(408000,leave) == -ERANGE);
    act.qos[0] = 0;
    assert(!tegra124_actmon_prepare(408000,leave) && live == other);
    act.qos[1] = 60000;
    assert(tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    assert(replay(408000) == -ERANGE);
    assert(df.previous_freq == 40800000 && live == other);
    assert(replay(1326000) == -ERANGE);
    for (fault=OPP; fault<=LATE_MIN; fault++) {
        act.qos[1] = INT_MAX;
        assert(tegra124_actmon_prepare(408000,leave) < 0);
        assert(!df.lock && !mem.reqs.rate_lock && !actmon_lock);
    }
    fault = OK;
    act.qos[0] = 0;
    other = 0;
    mem.reqs.rate_error = -EIO;
    assert(tegra124_actmon_prepare(408000,leave) == -EIO);
    mem.reqs.rate_error = 0;
    assert(!tegra124_actmon_prepare(408000,leave));
    profile.polling_ms = 0;
    assert(tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    assert(tegra124_actmon_prepare(312000,leave) == -EAGAIN);
    assert(!tegra124_actmon_release() && !tg.trip_khz && live == rates[0]);
    profile.polling_ms = ACTMON_SAMPLING_PERIOD;
    assert(!tegra124_actmon_prepare(408000,leave));
    df.suspend_count = 1;
    assert(tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    assert(tegra124_actmon_prepare(408000,leave) == -EAGAIN);
    assert(tegra124_actmon_release() == -EAGAIN && !tg.trip_khz);
    assert(tg.restore_pending);
    df.suspend_count = 0;
    tegra_actmon_monitoring(&tg,false);
    tegra_actmon_restore_pending(&tg);
    assert(!tg.restore_pending && live == rates[0]);
    tegra_actmon_monitoring(&tg,true);
    assert(!tegra124_actmon_prepare(408000,leave));
    unsigned last = rejected;
    tegra_actmon_monitoring(&tg,false);
    assert(rejected == last+1 && tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    assert(tegra124_actmon_lock(408000,true) == -EAGAIN);
    assert(!tegra124_actmon_release());
    tegra_actmon_monitoring(&tg,true);
    assert(!tegra124_actmon_prepare(408000,leave));
    tg.started = false;
    assert(tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    assert(tegra124_actmon_prepare(408000,leave) == -EAGAIN);
    tg.started = true;
    fail_once = true;
    profile.polling_ms = 0;
    last = writes;
    assert(!tegra124_actmon_release() && live == rates[0] && writes == last+2);
    profile.polling_ms = ACTMON_SAMPLING_PERIOD;
    assert(!tegra124_actmon_prepare(408000,leave));
    /* A failed IRQ update revokes the trip even if the old vote survives. */
    last = rejected;
    first_burst();
    fault = OPP;
    timed = race = true;
    start_transition();
    assert(poll_memory(113) == -EAGAIN);
    assert(finish && rejected == last+1 && !tg.leave && live == 68000000);
    timed = race = false;
    fault = OK;
    irq = ACTMON_DEV_INTR_CONSECUTIVE_LOWER;
    assert(actmon_thread_isr(100,&tg) == IRQ_HANDLED);
    assert(tegra124_actmon_lp_check(408000,NULL) == -EAGAIN);
    finish_decay();
    assert(!tegra124_actmon_release());
    assert(!tegra124_actmon_prepare(408000,leave));
    last = rejected;
    tegra124_actmon_detach(&tg);
    assert(!cpu_actmon && !tg.trip_khz && rejected == last+1 && !df.lock && !actmon_lock);
    return 0;
}
"""


MONITOR = r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#define __iomem
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define KHZ 1000
struct mutex { pthread_mutex_t raw; };
struct notifier_block { int dummy; };
struct delayed_work { int dummy; };
struct tegra_devfreq_device { int dummy; };
struct devfreq {
    struct mutex lock;
    struct profile { unsigned polling_ms; } *profile;
    struct governor { int (*event_handler)(struct devfreq *, unsigned, void *); } *governor;
    int suspend_count;
    bool system_suspended;
    unsigned long suspend_freq, resume_freq;
    struct devfreq *next;
};
enum { DEVFREQ_GOV_START, DEVFREQ_GOV_STOP, DEVFREQ_GOV_UPDATE_INTERVAL,
       DEVFREQ_GOV_SUSPEND, DEVFREQ_GOV_RESUME };
static struct profile profile = { 12 };
static struct devfreq df = { { PTHREAD_MUTEX_INITIALIZER }, &profile };
"""

EVENTS = r"""
static struct tegra_devfreq tg;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static bool clk_on, cpu_on, irq_on, enabling, contended;
static _Thread_local bool stopping;

static struct mutex *lock(struct mutex *m)
{
    if (stopping && m == &tg.event_lock) {
        assert(pthread_mutex_trylock(&m->raw) == EBUSY);
        pthread_mutex_lock(&gate);
        contended = true;
        pthread_cond_signal(&changed);
        pthread_mutex_unlock(&gate);
    }
    assert(!pthread_mutex_lock(&m->raw));
    return m;
}
static void unlock(struct mutex **m) { assert(!pthread_mutex_unlock(&(*m)->raw)); }
#define guard_at(n) struct mutex *held##n __attribute__((cleanup(unlock))) = lock
#define unique(n) guard_at(n)
#define guard(type) unique(__LINE__)
#define lockdep_assert_held(m) assert(pthread_mutex_trylock(&(m)->raw) == EBUSY)
static void draining(void)
{
    /* IRQ and delayed work both need the devfreq mutex to finish. */
    assert(!pthread_mutex_trylock(&df.lock.raw));
    assert(!pthread_mutex_unlock(&df.lock.raw));
    assert(!tg.monitoring);
}
static void enable_irq(unsigned irq)
{
    assert(!irq_on && clk_on && cpu_on && !tg.monitoring);
    irq_on = true;
    if (profile.polling_ms == 24) {
        pthread_mutex_lock(&gate);
        enabling = true;
        pthread_cond_signal(&changed);
        while (!contended)
            pthread_cond_wait(&changed, &gate);
        pthread_mutex_unlock(&gate);
    }
}
#define dev_get_drvdata(dev) (&tg)
#define actmon_writel(t,v,r) ((void)0)
#define dev_err(...) ((void)0)
#define clk_get_rate(clk) 68000000
#define clk_notifier_register(c,n) (assert(!clk_on), clk_on = true, 0)
#define cpufreq_register_notifier(n,t) (assert(!cpu_on), cpu_on = true, 0)
#define disable_irq(n) (draining(), assert(irq_on), irq_on = false)
#define cpufreq_unregister_notifier(n,t) (draining(), assert(!irq_on && cpu_on), cpu_on = false)
#define cancel_delayed_work_sync(w) (draining(), assert(!cpu_on))
#define clk_notifier_unregister(c,n) (draining(), assert(clk_on), clk_on = false)
#define tegra_actmon_stop_devices(t) ((void)0)
#define tegra_actmon_configure_device(t,d) ((void)0)
#define tegra_actmon_restore_pending(t) ((void)0)
#define devfreq_monitor_start(d) ((void)0)
#define devfreq_monitor_stop(d) ((void)0)
#define devfreq_monitor_suspend(d) ((void)0)
#define devfreq_monitor_resume(d) ((void)0)
static void devfreq_update_interval(struct devfreq *d, unsigned *delay)
{
    guard(mutex)(&d->lock);
    assert(!irq_on && !cpu_on && !clk_on);
    d->profile->polling_ms = *delay;
}
"""

SLEEP = r"""
static struct mutex devfreq_list_lock = { PTHREAD_MUTEX_INITIALIZER };
static struct devfreq *devfreq_list = &df;
#define list_for_each_entry(d,head,node) for (d = *(head); d; d = d->next)
#define mutex_lock(m) ((void)lock(m))
#define mutex_unlock(m) assert(!pthread_mutex_unlock(&(m)->raw))
#define atomic_read(p) (*(p))
#define atomic_inc_return(p) (++*(p))
#define atomic_dec_return(p) (--*(p))
#define dev_warn(...) ((void)0)
static unsigned target_errors;
#define devfreq_set_target(d,hz,flags) (target_errors++, -EIO)

static struct mutex actmon_lock = { PTHREAD_MUTEX_INITIALIZER };
static struct tegra_devfreq *cpu_actmon = &tg;
#define WRITE_ONCE(v,x) ((v) = (x))
#define wake_up_all(q) ((void)0)
#define tegra124_actmon_pin(t,fast) 0
#define tegra124_emc_unlock() ((void)0)
#define tegra_actmon_restore(t) 0
"""

SLEEP_CASES = r"""
static void leave(void) { assert(false); }
static void check_lp(bool ready)
{
    assert(tg.started == ready && tg.monitoring == ready);
    assert(irq_on == ready && cpu_on == ready && clk_on == ready);
    assert(tegra124_actmon_prepare(408000, leave) == (ready ? 0 : -EAGAIN));
    assert(tg.trip_khz == (ready ? 408000 : 0));
    assert(!tegra124_actmon_release() && !tg.trip_khz);
}

int main(void)
{
    struct governor gov = {tegra_governor_event_handler};
    struct devfreq late = {0};

    df.governor = &gov;
    tg.lp_cluster = true;
    assert(!pthread_mutex_init(&tg.event_lock.raw, NULL));
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_START, NULL));
    check_lp(true);
    for (unsigned i = 0; i < 2; i++) {
        /* dpm_prepare failed, so dpm_resume runs without dpm_suspend. */
        devfreq_resume();
        assert(df.suspend_count == 0);
        check_lp(true);
    }
    for (unsigned i = 0; i < 2; i++) {
        devfreq_suspend();
        assert(df.suspend_count == 1);
        check_lp(false);
        devfreq_resume();
        assert(df.suspend_count == 0);
        check_lp(true);
    }

    /* A cancelled system transition cannot release a runtime PM hold. */
    assert(!devfreq_suspend_device(&df));
    devfreq_resume();
    assert(df.suspend_count == 1);
    check_lp(false);
    devfreq_suspend();
    assert(df.suspend_count == 2);
    df.next = &late; /* Registered after the system suspend walk. */
    devfreq_resume();
    assert(df.suspend_count == 1 && late.suspend_count == 0);
    check_lp(false);
    assert(!devfreq_resume_device(&df));
    check_lp(true);

    /* A target error still leaves the suspend reference to unwind. */
    df.suspend_freq = 68000000;
    devfreq_suspend();
    assert(target_errors == 1 && df.suspend_count == 1);
    check_lp(false);
    devfreq_resume();
    assert(df.suspend_count == 0 && late.suspend_count == 0);
    check_lp(true);

    /* An unmatched resume must not retry a failed resume or start ACTMON. */
    df.suspend_freq = 0;
    df.resume_freq = 68000000;
    devfreq_suspend();
    devfreq_resume();
    devfreq_resume();
    assert(target_errors == 2 && df.suspend_count == 0);
    check_lp(false);
    df.resume_freq = 0;
    devfreq_suspend();
    devfreq_resume();
    check_lp(true);

    devfreq_suspend();
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_STOP, NULL));
    devfreq_resume();
    devfreq_resume();
    assert(df.suspend_count == 0 && tg.stopped);
    check_lp(false);
    return 0;
}
"""

STOP = r"""
static void *restart(void *arg)
{
    unsigned ms = 24;
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_UPDATE_INTERVAL, &ms));
    return NULL;
}
int main(void)
{
    pthread_t thread;
    unsigned ms = 10;
    assert(!pthread_mutex_init(&tg.event_lock.raw, NULL));
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_START, NULL));
    assert(tg.started && tg.monitoring && irq_on && cpu_on && clk_on);
    assert(!pthread_create(&thread, NULL, restart, NULL));
    pthread_mutex_lock(&gate);
    while (!enabling)
        pthread_cond_wait(&changed, &gate);
    pthread_mutex_unlock(&gate);
    /* STOP arrives between enabling the IRQ and publishing monitoring. */
    stopping = true;
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_STOP, NULL));
    stopping = false;
    assert(!irq_on && !cpu_on && !clk_on);
    assert(!pthread_join(thread, NULL));
    assert(contended && !tg.started && !tg.monitoring);
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_UPDATE_INTERVAL, &ms));
    assert(!tegra_governor_event_handler(&df, DEVFREQ_GOV_RESUME, NULL));
    assert(!tg.started && !tg.monitoring && !irq_on && !cpu_on && !clk_on);
    return 0;
}
"""


class LpEmc(unittest.TestCase):
    def setUp(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        self.drivers = self.kernel / "drivers"
        self.tg = (self.drivers / "devfreq/tegra30-devfreq.c").read_text()

    def run_monitor(self, cases):
        tg = self.tg
        state = tg[tg.index("struct tegra_devfreq {"):tg.index(
            "static const struct tegra_actmon_emc_ratio actmon_emc_ratios")]
        code = (MONITOR + state + EVENTS
                + functions(tg, "tegra_actmon_abort_lp", "tegra_actmon_monitoring", "tegra_actmon_resume",
                            "tegra_actmon_start", "tegra_actmon_pause", "tegra_actmon_stop",
                            "tegra_governor_event_handler"))
        code += cases
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "monitor"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-pthread", "-x", "c", "-", "-o", binary],
                           input=code, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_monitor_stop(self):
        self.run_monitor(STOP)

    def test_system_sleep(self):
        core = (self.drivers / "devfreq/devfreq.c").read_text()
        self.run_monitor(SLEEP + functions(core, "devfreq_suspend_device", "devfreq_resume_device",
                                           "devfreq_suspend", "devfreq_resume")
                         + functions(self.tg, "tegra124_actmon_ready", "tegra124_actmon_prepare",
                                     "tegra124_actmon_release") + SLEEP_CASES)

    def test_floor(self):
        drivers = self.drivers
        tg = self.tg
        core = (drivers / "devfreq/devfreq.c").read_text()
        clk = (drivers / "clk/tegra/clk-tegra124-emc.c").read_text()
        emc = (drivers / "memory/tegra/tegra124-emc.c").read_text()
        cluster = (self.kernel / "arch/arm/mach-tegra/cluster-tegra124.c").read_text()
        code = (COMMON + tg[tg.index("#define ACTMON_GLB_STATUS"):tg.index("static u32 actmon_readl")]
                + tg[tg.index("static const struct tegra_devfreq_soc_data tegra124_soc"):
                     tg.index("static const struct of_device_id tegra_devfreq_of_match")]
                + "static struct tegra_devfreq tg;\n"
                + functions(core, "devfreq_get_freq_range")
                + functions(tg, "do_percent", "actmon_isr_device", "actmon_cpu_to_emc_rate",
                            "actmon_cpu_floor", "actmon_device_target_freq", "actmon_cpu_freq_matters",
                            "actmon_update_target", "tegra_actmon_abort_lp", "tegra_actmon_monitoring",
                            "tegra_actmon_min", "tegra_devfreq_target", "tegra_governor_get_target")
                + TARGET + functions(core, "devfreq_update_target")
                + functions(tg, "tegra_actmon_restore", "tegra_actmon_restore_pending")
                + clk[clk.index("static u8 emc_timing_divisor"):clk.index(
                    "#ifdef CONFIG_TEGRA124_LP_CLUSTER", clk.index("static u8 emc_timing_divisor"))]
                + functions(clk, "tegra124_clk_emc_hw_matches")
                + functions(emc, "tegra124_emc_lp_voltage", "tegra124_emc_timing_active", "tegra124_emc_confirm",
                            "tegra124_emc_lock", "tegra124_emc_unlock")
                + tg[tg.index("static DEFINE_MUTEX(actmon_lock)"):tg.index("#endif", tg.index(
                    "static DEFINE_MUTEX(actmon_lock)"))]
                + IRQ + functions(tg, "actmon_thread_isr") + POLL
                + "".join(re.findall(r"^#define LP_(?:(?:POLL_MARGIN|PREPARE_WAIT)_MS|RETARGET).*\n", cluster, re.M))
                + functions(cluster, "lp_guard_status", "lp_memory_check", "lp_guard") + CASES)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "actmon"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-pthread", "-x", "c", "-", "-o", binary],
                           input=code, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LpEmc.kernel = Path(sys.argv.pop(1))
    unittest.main()
