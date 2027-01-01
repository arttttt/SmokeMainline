# SPDX-License-Identifier: GPL-2.0-only
"""Run the applied CPUFreq target paths and trip owner with a simulated clock."""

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
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
typedef uint16_t u16;
typedef unsigned long long u64;
typedef int64_t ktime_t;
#define unlikely(v) (v)
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v,x) ((v) = (x))
#define smp_load_acquire(p) (*(p))
#define smp_store_release(p,x) (*(p) = (x))
#define smp_rmb() ((void)0)
#define max(a,b) ((a) > (b) ? (a) : (b))
#define clamp(x,l,h) ((x) > (h) ? (h) : max(x,l))
#define pr_debug(...) do { if (0) printf(__VA_ARGS__); } while (0)
#define pr_err(...) ((void)0)
#define DEFINE_MUTEX(n) int n
static void mutex_lock(int *p) { assert(!(*p)++); }
static void mutex_unlock(int *p) { assert((*p)-- == 1); }
static void unlock(int **p) { mutex_unlock(*p); }
#define guard(type) int *locked __attribute__((cleanup(unlock))) = lock
static int *lock(int *p) { mutex_lock(p); return p; }
#define down_write mutex_lock
#define up_write mutex_unlock
#define down_write_trylock(p) (*(p) ? 0 : ++*(p))
#define lockdep_assert_held_write(p) assert(*(p))
#define local_clock() (++now)
#define kcalloc(n,size,gfp) calloc(n,size)
#define kfree free
#define FREQ_QOS_MIN 0
#define FREQ_QOS_MAX 1
static unsigned attempts, last_max_read;
static unsigned freq_qos_read_value(unsigned (*limits)[2], unsigned i)
{
    if (i == FREQ_QOS_MAX)
        last_max_read = attempts;
    return (*limits)[i];
}
#define CPUFREQ_RELATION_E 4
#define cpufreq_disabled() false
struct device { unsigned rate; } cpu;
struct cpufreq_freqs { unsigned old, new, flags; struct cpufreq_policy *policy; };
struct cpumask { unsigned bits; };
#define for_each_present_cpu(i) for (i=0;i<4;i++)
#define for_each_cpu(i,m) for_each_present_cpu(i) if ((m)->bits & (1U << i))
static struct cpumask all = {15};
static unsigned scales[4];
struct entry { unsigned frequency; } table[] = {{204000},{306000},{408000},{510000}};
struct cpufreq_policy {
    struct entry *freq_table;
    struct { unsigned min_freq; } cpuinfo;
    unsigned cpu, cur, min, max, constraints[2];
    bool inactive, strict_target, governor, suspended, force_target, efficiencies_available;
    struct cpumask *cpus, *related_cpus;
    bool transition_ongoing;
    void *transition_task;
    int rwsem;
    struct device *clk;
    void *driver_data;
    bool (*apply_limits)(struct cpufreq_policy *);
    struct cpufreq_stats *stats;
} p;
static struct {
    unsigned flags;
    int (*target_index)(struct cpufreq_policy *, unsigned);
    int (*target)(struct cpufreq_policy *, unsigned, unsigned);
    bool get_intermediate;
} driver, *cpufreq_driver = &driver;
struct private_data {
    const struct cpufreq_dt_platform_data *pdata;
    struct device *cpu_dev;
};
static unsigned refs, begin, end, writes, throttle, selected;
static bool bad_g, bad_lp, bad_source, stop, fail_once, bad_probe;
static unsigned emc_khz, fail_emc, emc_cap, park_failures;
static bool emc_lp, emc_locked, emc_late;
static int tegra124_actmon_lock(unsigned khz, bool lp)
{
    emc_khz = khz;
    emc_lp = lp;
    if (emc_cap) {
        p.constraints[1] = emc_cap;
        emc_cap = 0;
    }
    if (fail_emc == khz) return -EIO;
    assert(!emc_locked);
    emc_locked = true;
    return 0;
}
static bool tegra124_actmon_unlock(void)
{
    assert(emc_locked);
    emc_locked = false;
    return !emc_late;
}
static int tegra124_actmon_prepare(unsigned khz, void (*leave)(void))
{
    int err = tegra124_actmon_lock(khz,true);
    if (!err) assert(tegra124_actmon_unlock());
    return err;
}
static int tegra124_actmon_release(void)
{
    assert(p.cur == cpu.rate && !emc_locked);
    emc_khz = 0;
    emc_lp = false;
    return 0;
}
static unsigned late_min, late_max, next_max, third_max, traces;
#define get_cpu_device(i) (&cpu)
#define cpufreq_cpu_get(i) (++refs, &p)
#define cpufreq_cpu_put(policy) assert(refs--)
#define policy_is_inactive(policy) ((policy)->inactive)
#define cpufreq_generic_suspend(policy) 0
static unsigned cpufreq_generic_get(unsigned i) { return cpu.rate; }
#define clk_get_rate(c) ((c)->rate * 1000UL)
#define tegra124_cclkg_source_matches(on) (!bad_source)
static void refresh_frequency_limits(struct cpufreq_policy *policy);
static int dev_pm_opp_set_rate(struct device *d, unsigned long hz)
{
    assert(d == &cpu && begin == end + 1);
    assert(hz / 1000 <= p.constraints[1] && hz / 1000 != 312000);
    if (emc_khz && hz / 1000 > p.cur)
        assert(emc_locked && !emc_lp && emc_khz == hz / 1000);
    attempts++;
    if (park_failures && hz / 1000 == p.cpuinfo.min_freq && p.cur > p.cpuinfo.min_freq) {
        park_failures--;
        return -EIO;
    }
    if (bad_g || fail_once) {
        fail_once = false;
        return -EIO;
    }
    if (late_min) {
        p.constraints[0] = late_min;
        late_min = 0;
    }
    if (late_max) {
        p.constraints[1] = late_max;
        late_max = next_max;
        next_max = third_max;
        third_max = 0;
    }
    writes++;
    cpu.rate = hz / 1000;
    return 0;
}
#define CPUFREQ_PRECHANGE 0
#define CPUFREQ_POSTCHANGE 1
#define BUG_ON(v) assert(!(v))
#define WARN_ON(v) check(v)
static bool check(bool v) { assert(!v); return v; }
#define WARN_ON_ONCE WARN_ON
static struct task_struct { int id; } owner, worker, *current = &owner;
#define spin_lock(l) ((void)0)
#define spin_unlock(l) ((void)0)
#define wait_event(q,c) assert(c)
#define wake_up(q) ((void)0)
#define irqs_disabled() false
#define swap(a,b) do { unsigned t=a; a=b; b=t; } while (0)
#define adjust_jiffies(t,f) ((void)0)
#define trace_cpu_frequency(hz,cpu) (++traces)
#define cpumask_pr_args(m) 0, (void *)NULL
#define srcu_notifier_call_chain(q,t,f) notify(t,f)
#define SCHED_CAPACITY_SHIFT 10
#define per_cpu(v,i) scales[i]
#define supports_scale_freq_counters(cpus) false
#define arch_scale_freq_ref(i) 2116500
#define arch_set_freq_scale topology_set_freq_scale
#define scale_is(khz) (scales[0] == ((khz) << 10) / 2116500 && scales[3] == scales[0])
static void notify(unsigned event, struct cpufreq_freqs *f)
{
    assert(f->policy == &p && f->old == p.cur && p.transition_ongoing);
    if (event == CPUFREQ_POSTCHANGE) {
        assert(++end == begin);
        return;
    }
    assert(begin++ == end);
    if (throttle && f->new > 204000) {
        p.constraints[1] = throttle;
        throttle = 0;
    }
}
"""

TARGETS = r"""
static unsigned __resolve_freq(struct cpufreq_policy *policy, unsigned target,
                               unsigned low, unsigned high, unsigned relation, unsigned *idx)
{
    target = clamp(target, low, high);
    for (*idx = 0; *idx < 4; (*idx)++)
        if (table[*idx].frequency >= target) return table[*idx].frequency;
    abort();
}
#define __target_intermediate(p,f,i) (abort(),0)
"""

OWNER = r"""
static unsigned concurrent, setspeed, limits;
static int ask(unsigned khz)
{
    if (p.strict_target) setspeed = khz;
    return __cpufreq_driver_target(&p, khz, 0);
}
static void refresh_frequency_limits(struct cpufreq_policy *policy)
{
    assert(p.rwsem && !lp_lock);
    p.max = 204000;
    for (unsigned i = 1; i < 4; i++)
        if (table[i].frequency <= p.constraints[1]) p.max = table[i].frequency;
    p.min = clamp(p.constraints[0], 204000, p.max);
    limits++;
    if (p.strict_target) {
        /* Like userspace, reapply the saved request within the new bounds. */
        assert(!__cpufreq_driver_target(policy, clamp(setspeed, p.min, p.max), 0));
    } else {
        cpufreq_policy_apply_limits(policy);
        if (concurrent) {
            current = &worker;
            assert(!ask(concurrent));
            current = &owner;
            concurrent = 0;
        }
    }
}
static unsigned lp_target, lp_override, lp_mode, wakes;
static bool lp_slow, lp_fast;
static unsigned lp_stop;
#define lp_dark() true
#define lp_covers(cause) ((cause)->load)
#define lp_note(cause) ((void)(cause))
#define lp_because(why) ((void)0)
#define lp_work_reset() ((void)0)
#define lp_probe(mode,samples) ((void)(mode), 0)
static bool lp_ran;
static unsigned lp_cost_ms;
#define LP_PLLP_KHZ 408000
#define LP_PLLX_DIV2_KHZ 312000
#define wake_up_all(q) (++wakes)
#define lp_ask(why) (stop = true)
#define cclk_on_g() true
#define tegra124_dfll_is_locked() dfll_locked
#define readl(reg) read_policy()
#define CCLK_G 0
#define CCLK_BRIDGE 1
static struct device bridge = {102000}, *cclk[] = {&cpu, &bridge}, *cclk_g_parent = &cpu;
static bool dfll_locked, cclk_g_moved;
static unsigned cclk_g_policy = 1, policy_samples[2], policy_reads;
static bool connected;
static unsigned read_policy(void)
{
    assert(connected && policy_reads < 2);
    return policy_samples[policy_reads++];
}
static int clk_set_parent(struct device *d, struct device *parent)
{
    assert(d == &cpu && dfll_locked && cpu.rate == 204000);
    assert(parent == (connected ? &bridge : cclk_g_parent));
    connected = parent == cclk_g_parent;
    return 0;
}
#define ktime_before(t,d) ((t)<(d))
#define ktime_get() 0
static int tegra124_cclk_lp_select(void *parent, unsigned hz, ktime_t deadline, bool *attempted)
{
    assert(hz/1000 <= p.constraints[1] && !tegra124_get(0));
    if (bad_probe) return -EIO;
    int err = tegra124_actmon_lock(hz/1000,true);
    if (err) return err;
    assert(emc_lp && emc_khz == hz / 1000);
    *attempted = true;
    selected++;
    assert(tegra124_actmon_unlock());
    if (bad_lp) return -EIO;
    return 0;
}
static unsigned online, fail_remove;
static bool blocked;
static struct { int asked, back_ms; } lp_stats;
struct point { unsigned khz; void *parent; } lp_point, lp_other;
#define cpumask_clear(m) ((m)->bits = 0)
#define cpumask_set_cpu(i,m) ((m)->bits |= 1U << (i))
#define cpu_online(i) (online & (1U << (i)))
#define num_online_cpus() __builtin_popcount(online)
#define cpu_hotplug_disable() (blocked = true)
#define cpu_hotplug_enable() (blocked = false)
#define lp_cool() true
#define lp_core_init() 0
#define lp_get_points(khz) 0
#define lp_gpu_check(deadline,end,waited) 0
#define cpu_latency_qos_update_request(req,v) ((void)0)
#define dev_pm_qos_update_request(req,v) qos()
static int qos(void) { return 0; }
#define ktime_ms_delta(t,b) 0
#define clk_put(c) ((void)0)
#define msleep(t) ((void)0)
static int remove_cpu(unsigned i)
{
    if (i == fail_remove) return -EBUSY;
    online &= ~(1U << i);
    return 0;
}
static int add_cpu(unsigned i)
{
    if (blocked) return -EBUSY;
    assert(!refs && !lp_hold.policy);
    online |= 1U << i;
    return 0;
}
static int lp_with_core(void);
"""

CASES = r"""
static int choose(unsigned khz)
{
    tegra124_cpufreq_lp_bridge();
    assert(!tegra124_get(0));
    return tegra124_cpufreq_lp_select(khz, 100, lp_select);
}
static int lp_with_core(void)
{
    assert(blocked && online == 1 && lp_target == 408000);
    assert(emc_lp && emc_khz == lp_target);
    assert(add_cpu(1) == -EBUSY);
    int err = choose(lp_target);
    tegra124_cpufreq_lp_bridge();
    return err;
}
static int hold(bool slow)
{
    lp_fast = true;
    lp_slow = slow;
    return tegra124_cpufreq_lp_hold(lp_request, lp_leave, slow ? 312000 : 0);
}
static int release(void)
{
    tegra124_cpufreq_lp_bridge();
    int err = tegra124_cpufreq_lp_release();
    assert(!p.rwsem && !lp_lock && !refs && !lp_hold.policy && !emc_khz);
    assert(tegra124_get(0) == cpu.rate && begin == end);
    return err;
}
static void update_limits(unsigned low, unsigned high)
{
    p.constraints[0] = low;
    p.constraints[1] = high;
    current = &worker;
    down_write(&p.rwsem);
    refresh_frequency_limits(&p);
    up_write(&p.rwsem);
    current = &owner;
}
static void worker_target(unsigned khz)
{
    current = &worker;
    assert(!ask(khz));
    current = &owner;
}
static void high_limits(void)
{
    assert(!hold(false) && !choose(408000) && !ask(612000));
    update_limits(510000, 612000);
    assert(lp_hold.target == 612000 && !lp_target);
    assert(!release() && p.cur == 612000 && cpu.rate == 612000);
    update_limits(204000, 408000);
    assert(p.cur == 408000 && cpu.rate == 408000);
    update_limits(204000, 612000);
    assert(!hold(false) && !choose(408000) && !ask(612000));
    p.constraints[0] = 408000;
    late_max = 510000;
    next_max = 408000;
    third_max = 204000;
    unsigned before = attempts;
    assert(release() == -EAGAIN && p.cur == 204000 && cpu.rate == 204000);
    assert(attempts == before + 4 && !late_max);
}
int main(int argc, char **argv)
{
    struct private_data priv = { &tegra124_cpufreq_dt_data, &cpu };
    driver.flags = priv.pdata->flags;
    driver.target_index = set_target;
    struct cpumask boot = {1};
    online = 1;
    p.cpus = &boot;
    p.related_cpus = &all;
    p.freq_table = table;
    p.driver_data = &priv;
    p.apply_limits = priv.pdata->apply_limits;
    p.clk = &cpu;
    p.cpuinfo.min_freq = p.min = p.constraints[0] = cpu.rate = p.cur = 204000;
    p.max = p.constraints[1] = 510000;
    p.governor = true;
    if (argc > 1) {
        table[1].frequency = 408000;
        table[2].frequency = 510000;
        table[3].frequency = p.max = p.constraints[1] = 612000;
    }
#ifdef CONFIG_CPU_FREQ_STAT
    struct cpufreq_stats stats = {.max_state=4, .state_num=4};
    stats.time_in_state = calloc(4, sizeof(u64) + 5*sizeof(unsigned));
    stats.freq_table = (unsigned *)(stats.time_in_state + 4);
    stats.trans_table = stats.freq_table + 4;
    for (unsigned i=0; i<4; i++) stats.freq_table[i] = table[i].frequency;
    p.stats = &stats;
#endif
    if (argc > 1) {
        high_limits();
#ifdef CONFIG_CPU_FREQ_STAT
        free(stats.time_in_state);
#endif
        return 0;
    }
    /* G still notifies synchronously, including failure and retry. */
    bad_g = true;
    assert(ask(408000) == -EIO && begin == 2 && end == 2 && scale_is(204000));
    bad_g = false;
    assert(!ask(408000) && writes == 1 && scale_is(408000));
    assert(!ask(408000) && writes == 1 && begin == end);
    assert(!ask(510000));
    unsigned high = writes;
    assert(hold(false) == -EBUSY && writes == high && !refs && !lp_hold.policy);
    p.strict_target = true;
    assert(!ask(408000));
    bad_source = true;
    assert(hold(false) == -EIO && !refs && !lp_hold.policy);
    assert(p.cur == 408000 && cpu.rate == 408000);
    late_max = 306000;
    assert(hold(false) == -EIO && !refs && !lp_hold.policy);
    assert(p.cur == 306000 && cpu.rate == 306000 && p.max == 306000);
    p.max = p.constraints[1] = 510000;
    assert(!ask(408000));
    bad_source = false;
    assert(!hold(false) && !tegra124_get(0) && lp_target == 408000);
    assert(!choose(408000) && tegra124_get(0) == 408000 && scale_is(408000));
    p.strict_target = false;
    unsigned before = begin;
    assert(!ask(204000) && lp_target == 408000 && begin == before);
    assert(!ask(510000) && !lp_target && lp_stop_reason() == -ECANCELED);
    /* A request for policy->cur cancels the queued high target. */
    assert(!ask(408000) && lp_target == 408000 && begin == before);
    assert(!release() && cpu.rate == 408000);
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.state_num == 4 && stats.trans_table[1*4+2] == 1);
    unsigned saved = stats.trans_table[2], total = stats.total_trans;
    assert(saved && stats.last_index == 2);
#endif
    assert(!hold(true));
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.state_num == 5 && stats.freq_table[4] == 312000);
    assert(stats.trans_table[2] == saved && stats.total_trans == total+1);
    assert(stats.trans_table[2*5] && stats.last_index == 0);
#endif
    assert(!choose(408000));
    assert(!ask(306000) && lp_target == 312000 && p.cur == 408000);
    assert(!ask(408000) && lp_target == 408000);
    assert(!ask(204000) && !choose(312000) && scale_is(312000));
    assert(tegra124_get(0) == 312000 && p.cur == 312000 && cpu.rate == 204000);
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.last_index == 4 && stats.trans_table[2*5+4]);
#endif
    lp_override = 408000;
    tegra124_cpufreq_lp_recheck();
    assert(lp_target == 312000);
    lp_mode = LP_MODE_ALWAYS;
    tegra124_cpufreq_lp_recheck();
    assert(lp_target == 408000 && !choose(408000));
    p.strict_target = true;
    assert(!ask(306000) && !lp_target && !release() && cpu.rate == 306000);
    p.strict_target = false;
    lp_override = 0;
    /* MIN and cooling can change before policy work and during return. */
    assert(!hold(true) && !choose(312000));
    p.constraints[0] = 408000;
    assert(!ask(306000) && lp_target == 408000);
    assert(!choose(408000));
    p.constraints[0] = 510000;
    assert(!ask(510000) && !lp_target && lp_stop_reason() == -ECANCELED);
    p.constraints[1] = 204000;
    cclk_g_moved = true;
    assert(tegra124_cclk_leave() == -EBUSY && !connected);
    dfll_locked = true;
    cpu.rate = 408000;
    assert(tegra124_cclk_leave() == -EBUSY && !connected);
    cpu.rate = 204000;
    /* A mismatch on either read must restore the bridge and allow a retry. */
    for (unsigned i = 0; i < 2; i++) {
        policy_samples[0] = policy_samples[1] = cclk_g_policy;
        policy_samples[i] = 0;
        policy_reads = 0;
        assert(tegra124_cclk_leave() == -EIO && policy_reads == i + 1);
        assert(!connected && cclk_g_moved);
    }
    policy_samples[0] = policy_samples[1] = cclk_g_policy;
    policy_reads = 0;
    assert(!tegra124_cclk_leave() && policy_reads == 2 && connected && !cclk_g_moved);
    assert(!release() && cpu.rate == 204000 && p.min == p.max);
    assert(hold(true) == -EBUSY && !refs);
    p.constraints[0] = 204000;
    p.max = p.constraints[1] = 510000;
    assert(!hold(true) && !choose(312000));
    assert(!ask(408000));
    unsigned prev = selected;
    throttle = 306000;
    assert(choose(408000) == -ECANCELED && selected == prev);
    assert(!release() && cpu.rate == 306000);
    p.max = p.constraints[1] = 510000;
    assert(!hold(true) && !choose(312000));
    assert(!ask(510000) && !lp_target && lp_stop_reason() == -ECANCELED);
    throttle = 204000;
    assert(!release() && cpu.rate == 204000 && p.cur == 204000);
    p.max = p.constraints[1] = 510000;
    assert(!hold(true));
    p.rwsem = 1;
    assert(choose(312000) == -EBUSY && p.rwsem == 1);
    p.rwsem = 0;
    assert(!choose(312000));
    assert(tegra124_policy_suspend(&p) == -EBUSY && stop);
    assert(!release() && !tegra124_policy_suspend(&p));
    stop = false;
    assert(!hold(true));
    p.inactive = true;
    tegra124_policy_exit(&p);
    assert(stop && !release());
    p.inactive = stop = false;
    /* A synthetic limits target for parked G must not displace real work. */
    assert(!ask(204000) && !hold(false) && !choose(408000) && !ask(510000));
    p.constraints[0] = 306000;
    unsigned calls = limits;
    assert(!release() && limits == calls + 1 && cpu.rate == 510000 && p.cur == 510000);
    p.min = p.constraints[0] = 204000;
    assert(!ask(408000) && !hold(false) && !choose(408000) && !ask(510000));
    p.constraints[0] = 306000;
    p.constraints[1] = 408000;
    assert(!release() && cpu.rate == 408000 && p.max == 408000);
    p.min = p.constraints[0] = 204000;
    p.max = p.constraints[1] = 510000;
    assert(!hold(false) && !choose(408000) && !ask(510000));
    p.constraints[0] = 306000;
    concurrent = 408000;
    assert(!release() && !concurrent && cpu.rate == 408000);
    p.min = p.constraints[0] = 204000;

    /* Independent policy work can run even before the first LP selection. */
    assert(!ask(204000) && !hold(false) && !ask(510000));
    update_limits(306000, 510000);
    assert(!lp_target && lp_hold.target == 510000 && lp_stop_reason() == -ECANCELED);
    assert(!release() && cpu.rate == 510000 && p.cur == 510000);
    update_limits(204000, 408000);
    assert(p.cur == 408000 && cpu.rate == 408000);
    update_limits(204000, 510000);
    assert(!hold(false) && !choose(408000) && !ask(510000));
    update_limits(204000, 408000);
    assert(!lp_target && lp_hold.target == 510000);
    worker_target(408000);
    assert(lp_target == 408000 && lp_hold.target == 408000);
    worker_target(204000);
    assert(lp_target == 408000 && lp_hold.target == 204000);
    assert(!release() && cpu.rate == 204000);

    /* A limit update can change the LP point without losing the request. */
    update_limits(204000, 510000);
    assert(!ask(408000) && !hold(true) && !choose(408000));
    update_limits(204000, 306000);
    assert(lp_hold.target == 408000 && !lp_target);
    update_limits(204000, 510000);
    assert(!lp_target);
    worker_target(306000);
    assert(lp_target == 312000 && !choose(312000));
    update_limits(408000, 510000);
    assert(lp_target == 408000 && lp_hold.target == 306000 && !choose(408000));
    update_limits(204000, 510000);
    assert(lp_target == 312000 && lp_hold.target == 306000);
    assert(!release() && cpu.rate == 306000);

    /* Strict userspace still supplies a fresh target via its own callback. */
    p.strict_target = true;
    assert(!ask(408000) && !hold(false) && !choose(408000) && !ask(510000));
    worker_target(306000);
    assert(!lp_target && lp_hold.target == 306000);
    update_limits(204000, 510000);
    assert(!release() && cpu.rate == 306000);
    p.strict_target = false;

    /* Cancellation has both notifier pairs but no hardware transitions. */
    assert(!ask(204000) && !hold(false));
    unsigned seen = traces, started = begin, previous = selected;
#ifdef CONFIG_CPU_FREQ_STAT
    total = stats.total_trans;
    unsigned up = stats.trans_table[2], down = stats.trans_table[2*5];
#endif
    throttle = 204000;
    assert(choose(408000) == -ECANCELED && selected == previous);
    assert(begin == started + 2 && end == begin && scale_is(204000) && traces == seen);
    assert(!release() && p.cur == 204000 && cpu.rate == 204000);
    p.max = p.constraints[1] = 510000;
    throttle = 204000;
    assert(ask(510000) == -EAGAIN && traces == seen && scale_is(204000));
    p.constraints[1] = 510000;
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.total_trans == total && stats.last_index == 0);
    assert(stats.trans_table[2] == up && stats.trans_table[2*5] == down);
#endif
    /* The final clock probe and the mux operation can both return -EIO. */
    assert(!hold(false));
    started = begin;
    bad_probe = true;
    assert(choose(408000) == -EIO && selected == previous && traces == seen);
    assert(begin == started + 2 && end == begin && scale_is(204000));
    bad_probe = false;
    assert(!release() && p.cur == 204000);
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.total_trans == total && stats.last_index == 0);
    assert(stats.trans_table[2] == up && stats.trans_table[2*5] == down);
#endif
    /* Once clk_set_parent was attempted, keep normal failure accounting. */
    assert(!hold(false));
    bad_lp = true;
    assert(choose(408000) == -EIO && selected == previous + 1 && traces == seen + 2);
    assert(begin == started + 4 && end == begin && scale_is(204000));
    bad_lp = false;
    assert(!release());
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.total_trans == total + 2 && stats.last_index == 0);
    assert(stats.trans_table[2] == up + 1 && stats.trans_table[2*5] == down + 1);
#endif

    /* A new aggregate may arrive while the OPP operation sleeps. */
    assert(!hold(false) && !choose(408000) && !ask(510000));
    late_max = 306000;
    calls = attempts;
    assert(!release() && cpu.rate == 306000 && p.cur == 306000 && p.max == 306000);
    assert(attempts == calls + 2 && scale_is(306000));
    p.max = p.constraints[1] = 510000;
    assert(!hold(false) && !choose(408000) && !ask(510000));
    p.constraints[0] = 306000;
    late_max = 408000;
    next_max = 306000;
    calls = attempts;
    assert(!release() && cpu.rate == 306000 && p.cur == 306000 && scale_is(306000));
    assert(p.min == 306000 && p.max == 306000 && attempts == calls + 3 && !late_max);
    /* An already active floor above the parking rate prevents entry. */
    assert(hold(false) == -EBUSY && !refs && !lp_hold.policy);
    update_limits(204000, 510000);

    /* A floor may arrive after the OPP operation has started. */
    assert(!hold(false) && !choose(408000) && !ask(306000));
    late_min = 408000;
    calls = attempts;
    assert(!release() && cpu.rate == 408000 && p.min == 408000 && attempts == calls + 2);
    update_limits(204000, 510000);
    /* A strict request on a single CPU gets one automatic retry. */
    p.max = p.constraints[1] = 510000;
    p.strict_target = true;
    assert(!ask(408000) && !hold(false) && !choose(408000) && !ask(510000));
    fail_once = true;
    calls = attempts;
    assert(!release() && cpu.rate == 510000 && attempts == calls + 2);
    assert(!ask(408000) && !hold(false) && !choose(408000) && !ask(510000));
    bad_g = true;
    calls = attempts;
    assert(release() == -EIO && p.cur == 204000 && cpu.rate == 204000);
    assert(attempts == calls + 2 && scale_is(204000));
    bad_g = false;
    assert(!ask(510000) && cpu.rate == 510000 && online == 1);
    assert(!ask(408000));
    p.strict_target = false;
    /* The check before hotplug agrees with the one that takes CPUFreq over. */
    for (unsigned i = 0; i < 6; i++) {
        unsigned seen_khz;
        bool fits;

        if (i == 1) p.constraints[0] = 306000;
        if (i == 2) p.min = 306000;
        if (i == 3) p.constraints[1] = 306000;
        if (i == 4) p.suspended = true;
        if (i == 5) p.strict_target = true;
        fits = tegra124_cpufreq_lp_fits(i == 5 ? 306000 : 408000, &seen_khz);
        assert(fits == !i && seen_khz == 408000 && !refs && !p.rwsem);
        p.min = p.constraints[0] = 204000;
        p.constraints[1] = 510000;
        p.suspended = p.strict_target = false;
    }
    /* A failed entry leaves G untouched. Selection failures do not publish LP. */
    fail_emc = 408000;
    calls = attempts;
    assert(hold(false) == -EIO && !emc_khz && attempts == calls && !refs);
    fail_emc = 0;
    assert(!hold(true) && emc_lp && emc_khz == 408000);
    assert(!ask(306000) && lp_target == 312000);
    fail_emc = 312000;
    before = selected;
    assert(choose(312000) == -EIO && selected == before && !tegra124_get(0));
    assert(!release() && cpu.rate == 306000);
    fail_emc = 0;
    assert(!hold(true) && emc_lp && emc_khz == 312000 && !choose(312000));
    assert(!ask(408000) && !choose(408000) && emc_khz == 408000 && emc_lp);
    assert(!ask(510000));
    fail_emc = 510000;
    calls = attempts;
    assert(release() == -EIO && attempts == calls && cpu.rate == 204000);
    fail_emc = 0;
    assert(!hold(false) && !choose(408000) && !ask(510000));
    emc_late = true;
    calls = attempts;
    assert(release() == -ERANGE && attempts == calls + 4 && cpu.rate == 204000);
    emc_late = false;
    /* Losing EMC confirmation after the write requires parking even without a CPU cap. */
    for (unsigned cap = 0; cap < 2; cap++) {
        assert(!hold(false) && !choose(408000) && !ask(510000));
        emc_late = true;
        park_failures = 1;
        late_max = cap ? 306000 : 0;
        calls = attempts;
        assert(release() == -EIO && attempts == calls + 3 && !park_failures);
        assert(last_max_read == attempts);
        assert(cpu.rate == 204000 && p.cur == cpu.rate && scale_is(204000));
        assert(p.constraints[1] == (cap ? 306000 : 510000) && p.cur <= p.constraints[1]);
        emc_late = false;
        update_limits(204000, 510000);
    }
    /* A persistent parking failure must not spin in release. */
    assert(!hold(false) && !choose(408000) && !ask(510000));
    emc_late = true;
    park_failures = 3;
    calls = attempts;
    assert(release() == -EIO && attempts == calls + 3 && park_failures == 1);
    assert(last_max_read == attempts && p.cur == cpu.rate && cpu.rate == 510000);
    park_failures = 0;
    emc_late = false;
    assert(!ask(204000));
    assert(!hold(false) && !choose(408000) && !ask(510000));
    emc_cap = 204000;
    calls = attempts;
    assert(!release() && attempts == calls && cpu.rate == 204000);
    update_limits(204000, 510000);
    assert(!ask(408000));

    /* Restore precisely the CPUs removed by the trip, also on failure. */
    lp_point.khz = 408000;
    for (unsigned mask=1; mask<16; mask+=2) {
        online = mask;
        assert(!lp_trip(lp_mode) && online == mask && !blocked);
        bad_lp = true;
        assert(lp_trip(lp_mode) == -EIO && online == mask && !blocked);
        bad_lp = false;
    }
    fail_remove = 2;
    assert(lp_trip(lp_mode) == -EBUSY && online == 15 && !blocked);
    assert(begin == end && !refs && !lp_lock && !p.rwsem && wakes);
#ifdef CONFIG_CPU_FREQ_STAT
    assert(stats.state_num == 5);
    free(stats.time_in_state);
#else
    cpufreq_stats_free_table(&p);
#endif
    return 0;
}
"""


class LpCpuFreq(unittest.TestCase):
    def test_driver(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        drivers = self.kernel / "drivers/cpufreq"
        core = (drivers / "cpufreq.c").read_text()
        header = (self.kernel / "include/linux/cpufreq.h").read_text()
        dt = (drivers / "cpufreq-dt.c").read_text()
        pdata = (drivers / "cpufreq-dt.h").read_text()
        tg = (drivers / "tegra124-cpufreq.c").read_text()
        stats = (drivers / "cpufreq_stats.c").read_text()
        cluster = (self.kernel / "arch/arm/mach-tegra/cluster-tegra124.c").read_text()
        why = (self.kernel / "include/trace/events/tegra124_lp.h").read_text()
        self.assertIn("policy->apply_limits = priv->pdata ? priv->pdata->apply_limits : NULL", dt)
        self.assertIn("dt_cpufreq_driver.flags |= data->flags", dt)
        self.assertIn("data->get ? data->get : cpufreq_generic_get", dt)
        self.assertNotIn("cpufreq_stop_governor", tg)
        self.assertNotIn("lp_emc", cluster)
        code = (COMMON + pdata[pdata.index("struct cpufreq_dt_platform_data {"):pdata.index("\n};")+3]
                + "\n#define BIT(i) (1U << (i))\n"
                + "".join(re.findall(r"^#define CPUFREQ_(?:ASYNC_NOTIFICATION|ALWAYS_TARGET).*\n",
                                     header, re.M))
                + "#ifdef CONFIG_CPU_FREQ_STAT\nstatic u64 now;\n"
                + stats[stats.index("struct cpufreq_stats {"):stats.index("static ssize_t")]
                + functions(stats, "freq_table_get_index", "cpufreq_stats_add_freq",
                            "cpufreq_stats_record_transition")
                + "#else\n" + header[header.index("static inline int cpufreq_stats_add_freq"):
                                      header.index("#endif /* CONFIG_CPU_FREQ_STAT */")] + "#endif\n"
                + functions((self.kernel / "drivers/base/arch_topology.c").read_text(),
                            "topology_set_freq_scale")
                + functions(core, "cpufreq_notify_transition", "cpufreq_freq_transition_begin",
                            "cpufreq_finish_transition", "cpufreq_freq_transition_cancel",
                            "cpufreq_freq_transition_end")
                + TARGETS + functions(dt, "set_target")
                + functions(core, "__target_index", "__cpufreq_driver_target")
                + "#define CPUFREQ_RELATION_HE 5\n#define CPUFREQ_RELATION_LE 4\n"
                + functions(header, "cpufreq_policy_apply_limits")
                + tg[tg.index("static DEFINE_MUTEX(lp_lock)"):tg.index("#endif /* !MODULE */")]
                + "#endif\n" + OWNER
                + functions((self.kernel / "arch/arm/mach-tegra/cclk-tegra124.c").read_text(),
                            "tegra124_cclk_leave")
                + why[why.index("enum tegra124_lp_why {"):why.index("};") + 3]
                + cluster[cluster.index("struct lp_cause {"):cluster.index("static DEFINE_SPINLOCK")]
                + cluster[cluster.index("#define LP_BACK_MIN_MS"):cluster.index("#define LP_BACK_MS")]
                + cluster[cluster.index("enum lp_mode"):cluster.index("static unsigned int lp_mode")]
                + functions(cluster, "lp_stop_reason", "lp_leave", "lp_request", "lp_step", "lp_select",
                            "lp_retry", "lp_unwind", "lp_alone", "lp_add_cpus", "lp_cancelled", "lp_trip") + CASES)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "policy"
            for stats_on in (False, True):
                with self.subTest(stats=stats_on):
                    flags = ["-DCONFIG_CPU_FREQ_STAT"] if stats_on else []
                    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror",
                                    *flags, "-x", "c",
                                    "-", "-o", binary], input=code, text=True, check=True)
                    subprocess.run([binary], check=True, timeout=5)
                    subprocess.run([binary, "high"], check=True, timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LpCpuFreq.kernel = Path(sys.argv.pop(1))
    unittest.main()
