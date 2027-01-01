# SPDX-License-Identifier: GPL-2.0-only
"""Run the automatic LP policy against threads, ondemand and CPU hotplug in virtual time."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def functions(src, *names):
    result = ""
    for name in names:
        start = re.search(r"^(?:static )?(?:bool|void|int|unsigned int) " + name + r"\(", src, re.M).start()
        result += src[start:src.index("\n}", start) + 2] + "\n"
    return result


COMMON = r"""
#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t u64;
typedef int64_t s64, ktime_t;
#define HZ 1000
#define NR_CPUS 4
#define NSEC_PER_USEC 1000L
#define USEC_PER_MSEC 1000L
#define MSEC_PER_SEC 1000L
#define BIT(i) (1UL << (i))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(*(a)))
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v,x) ((v) = (x))
#define smp_mb__before_atomic() ((void)0)
#define smp_store_mb(v,x) WRITE_ONCE(v,x)
#define smp_store_release(p,x) (*(p) = (x))
#define smp_load_acquire(p) (*(p))
#define set_bit(i,p) (*(p) |= BIT(i))
#define clear_bit(i,p) (*(p) &= ~BIT(i))
#define test_and_clear_bit(i,p) ({ bool was = *(p) & BIT(i); clear_bit(i,p); was; })
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define clamp(v,l,h) min(max(v,l),h)
#define div_u64(a,b) ((a)/(b))
#define div64_u64(a,b) ((a)/(b))
#define DEFINE_SPINLOCK(name) int name
#define spinlock_irqsave 0
#define guard(type) (void)
#define pr_err(...) ((void)0)
#define DECLARE_WAIT_QUEUE_HEAD(q) int q
#define wake_up_all(q) ((void)(q))
#define sched_set_fifo_low(t) ((void)(t))

/* Microseconds since the start. */
static u64 time_us;
#define ktime_get() ((ktime_t)time_us)
#define get_jiffies_64() (time_us / 1000)
#define ktime_before(t,d) ((t)<(d))
#define ktime_add_ms(t,d) ((t)+(d)*1000)
#define ktime_ms_delta(t,b) (((t)-(b))/1000)
#define msecs_to_jiffies(ms) (ms)
#define jiffies_to_msecs(j) (j)

struct task_struct { u64 ran; } trip_thread, *const current = &trip_thread;
#define task_sched_runtime(t) ((t)->ran * 1000)
struct cpumask { unsigned bits; };
#define cpumask_clear(p) ((p)->bits = 0)
#define cpumask_set_cpu(i,p) ((p)->bits |= BIT(i))
static unsigned online = 15;
#define for_each_present_cpu(i) for ((i)=0; (i)<4; ++(i))
#define for_each_cpu(i,p) for_each_present_cpu(i) if ((p)->bits & BIT(i))
#define for_each_online_cpu(i) for_each_present_cpu(i) if (online & BIT(i))
#define cpu_online(i) (online & BIT(i))
#define num_online_cpus() __builtin_popcount(online)
#define num_present_cpus() 4U

struct device { bool active; } head;
struct platform_device { struct device dev; };
struct device_node { int id; };
#define for_each_compatible_node(np,from,name) \
    for (np = &(struct device_node){1}; np; np = NULL)
#define of_find_device_by_node(np) ((void)(np), (struct platform_device *)&head)
#define pm_runtime_suspended(d) (!(d)->active)
#define put_device(d) ((void)(d))
"""

MODEL = r"""
/* Work in kHz * us. Each job is a number of equal threads. */
struct job { u64 at, every, work; unsigned threads; };
static struct job jobs[4];
static u64 left[4][4];
static u64 idle[4];
static unsigned runnable, cur = 204000, rate, pmin = 204000, pmax = 2116500;
static int latency = 2000000000;
static bool strict, held, screen_on, worker;
static u64 sampled, last_wall, last_idle[4];
static unsigned prev_load[4];
static unsigned attempts, removals, runs;
static u64 lp_us, until, done_at;
static jmp_buf done;
static struct { int result, why; unsigned khz, load, waiting, backlog, stay, total, back, retry; } log_[64];
static unsigned logged;
struct at { u64 at; int what; unsigned arg; };
enum { NOTHING, KEY, SCREEN, DISPLAY, MODE, MIN_RATE };
static struct at events[8];

static void trace_tegra124_lp_trip(int result, int why, unsigned khz, unsigned load,
                                   unsigned waiting, unsigned backlog, unsigned stay,
                                   unsigned total, unsigned back, unsigned retry)
{
    assert(logged < ARRAY_SIZE(log_));
    log_[logged++] = (__typeof__(log_[0])){result,why,khz,load,waiting,backlog,stay,total,back,retry};
    if (getenv("LP_TRACE"))
        fprintf(stderr, "%8.3f result=%d why=%d request=%u load=%u waiting=%u backlog=%u stay=%u total=%u back=%u retry=%u\n",
               time_us / 1e6, result, why, khz, load, waiting, backlog, stay, total, back, retry);
}
#define nr_running() (runnable + worker)
static u64 get_cpu_idle_time(unsigned cpu, u64 *wall, int io) { *wall = time_us; return idle[cpu]; }
static int cpu_latency_qos_limit(void) { return latency; }
/* The backlight lookup takes a mutex, which a wait condition must not do. */
static bool asleep;
#define lp_screen_off() (assert(!asleep), !screen_on)
static unsigned lp_request(unsigned khz, bool strict, bool limits_only);
#define tegra124_cpufreq_lp_allowed(khz) (held && (khz) >= pmin && (khz) <= pmax)
static bool lp_slow, lp_fast;
static bool tegra124_cpufreq_lp_fits(unsigned khz, unsigned *freq)
{
    *freq = cur;
    return pmin <= 204000 && khz <= pmax && (!strict || cur == khz);
}

/* dbs_update() and od_update() for the G range. */
static void governor(void)
{
    unsigned cpu, most = 0;
    u64 wall = time_us - last_wall;

    last_wall = time_us;
    for_each_online_cpu(cpu) {
        u64 rest = idle[cpu] - last_idle[cpu];
        unsigned load = wall ? 100 * (wall - rest) / wall : prev_load[cpu];

        last_idle[cpu] = idle[cpu];
        if (rest > 40000 && prev_load[cpu]) {
            load = prev_load[cpu];
            prev_load[cpu] = 0;
        } else {
            prev_load[cpu] = load;
        }
        most = max(most, load);
    }
    unsigned khz = most > 95 ? pmax : 204000 + most * 19125;
    khz = clamp((khz + 51000) / 102000 * 102000, pmin, pmax);
    worker = true;
    if (held)
        lp_request(khz, strict, false);
    else
        cur = khz;
    worker = false;
}
static void restart_governor(void)
{
    sampled = last_wall = time_us;
    memcpy(last_idle, idle, sizeof(idle));
    memset(prev_load, 0, sizeof(prev_load));
}
static void event(struct at *e)
{
    switch (e->what) {
    case KEY: lp_because(TEGRA124_LP_INPUT); lp_ask(LP_STOP_LEAVE); break;
    case SCREEN: screen_on = e->arg; break;
    case DISPLAY: head.active = e->arg; break;
    case MODE: lp_mode = e->arg; lp_because(TEGRA124_LP_MODE); lp_ask(LP_STOP_LEAVE); break;
    case MIN_RATE: pmin = e->arg; if (held) lp_request(max(pmin, 204000U), strict, true); break;
    }
    e->what = NOTHING;
}
/* Advance by 100 us. @own is time that the trip or hotplug spends on CPU0. */
static void step(bool own, bool counted)
{
    unsigned cpu = 0;

    if (time_us >= until) longjmp(done, 1);
    for (unsigned i = 0; i < ARRAY_SIZE(events); i++)
        if (events[i].what && events[i].at <= time_us) event(&events[i]);
    for (unsigned i = 0; i < ARRAY_SIZE(jobs); i++) {
        if (!jobs[i].threads || time_us < jobs[i].at) continue;
        for (unsigned t = 0; t < jobs[i].threads; t++) left[i][t] += jobs[i].work;
        jobs[i].at = jobs[i].every ? jobs[i].at + jobs[i].every : UINT64_MAX;
    }
    bool used[4] = { own };
    if (own && counted) trip_thread.ran += 100;
    runnable = 0;
    for (unsigned i = 0; i < 16; i++) {
        u64 *work = &left[i / 4][i % 4];
        if (!*work) continue;
        while (cpu < 4 && (!(online & BIT(cpu)) || used[cpu])) cpu++;
        if (cpu < 4) {
            used[cpu] = true;
            *work -= min(*work, 100ULL * (held ? rate : cur));
            if (!*work) done_at = time_us + 100;
        }
        runnable += *work != 0;
    }
    bool any = own;
    for_each_online_cpu(cpu) {
        if (used[cpu]) any = true;
        else idle[cpu] += 100;
    }
    time_us += 100;
    if (rate == LP_PLLP_KHZ && held) lp_us += 100;
    /* The scheduler calls the governor only from a busy CPU. */
    if (any && time_us - sampled >= 20000) { sampled = time_us; governor(); }
}
static void pass(unsigned ms, bool own, bool counted) { for (ms *= 10; ms; ms--) step(own, counted); }
#define condition(cond) ({ asleep = true; bool met_ = (cond); asleep = false; met_; })
#define wait_event_idle(q,cond) do { while (!condition(cond)) step(false,false); } while (0)
#define wait_event_idle_timeout(q,cond,d) ({ \
    u64 end_ = time_us + (d) * 1000; \
    while (!condition(cond) && time_us < end_) step(false,false); \
    step(true, true); /* the wakeup */ \
    condition(cond); \
})
#define PM_QOS_MAX_FREQUENCY_DEFAULT_VALUE (-1)
#define dev_pm_qos_update_request(req,v) 0
#define clk_put(c) ((void)0)
#define lp_core_init() 0
#define lp_get_points(khz) 0
#define lp_gpu_check(a,b,c) 0
#define lp_cool() (attempts++, true)
#define cpu_latency_qos_update_request(...) ((void)0)
/* 30 ms per CPU each way, most of it work on CPU0. Online CPUs restart the governor. */
static int remove_cpu(unsigned cpu)
{
    pass(30, true, false);
    online &= ~BIT(cpu);
    restart_governor();
    /* The first sample after a restart covers only the callback itself. */
    cur = pmax;
    removals++;
    return 0;
}
static int lp_add_cpus(const struct cpumask *cpus)
{
    unsigned cpu;
    for_each_cpu(cpu, cpus) { pass(30, true, false); online |= BIT(cpu); restart_governor(); }
    return 0;
}
#define cpu_hotplug_disable() ((void)0)
#define cpu_hotplug_enable() ((void)0)
#define tegra124_cpufreq_lp_hold(a,b,c) hold()
static int hold(void)
{
    held = true;
    rate = 204000;
    if (!lp_request(cur, strict, false)) { held = false; return -EBUSY; }
    return 0;
}
static int tegra124_cpufreq_lp_release(void) { held = false; return 0; }
static struct { void *parent; unsigned khz; } lp_point = { .khz = LP_PLLP_KHZ }, lp_other;
static int lp_stop_reason(void);
static bool lp_dark(void);
/* Preparation, the stay with its sensor scans and the return to G. */
static int lp_with_core(void)
{
    int err;
    ktime_t since;

    pass(20, true, true);
    err = lp_stop_reason();
    if (err) { pass(20, true, true); return err; }
    lp_stats.trips++;
    runs++;
    rate = LP_PLLP_KHZ;
    since = ktime_get();
    while (!(err = lp_stop_reason())) {
        wait_event_idle_timeout(lp_wait, lp_stop_reason(), 150);
        if (lp_stop_reason()) continue;
        pass(2, true, true);
        if (!lp_dark()) { lp_because(TEGRA124_LP_SCREEN); break; }
    }
    lp_ran = true;
    lp_stay_ms = ktime_ms_delta(ktime_get(), since);
    if (!err) lp_stats.asked = ktime_get();
    rate = 204000;
    pass(60, true, true);
    return err == LP_WITHDRAWN ? 0 : err;
}
"""

CASES = r"""
static void run(unsigned seconds, struct job *load)
{
    time_us = lp_us = done_at = trip_thread.ran = 0;
    attempts = removals = runs = logged = 0;
    lp_stop = 0;
    lp_mode = LP_MODE_AUTO;
    lp_busy = held = screen_on = head.active = worker = false;
    online = 15;
    cur = 204000;
    lp_cost_ms = LP_BACK_MS;
    memset(&lp_stats, 0, sizeof(lp_stats));
    memset(left, 0, sizeof(left));
    memset(jobs, 0, sizeof(jobs));
    memset(idle, 0, sizeof(idle));
    restart_governor();
    if (load) memcpy(jobs, load, sizeof(jobs));
    until = seconds * 1000000ULL;
    if (!setjmp(done)) lp_thread(NULL);
    if (getenv("LP_TRACE"))
        fprintf(stderr, "attempts %u removals %u runs %u aborted %u skipped %u lp_ms %llu\n", attempts,
                removals, runs, lp_stats.aborted, lp_stats.skipped, (unsigned long long)lp_us / 1000);
}
#define load(...) ((struct job[4]){__VA_ARGS__})
#define at(...) memcpy(events, (struct at[]){__VA_ARGS__}, sizeof((struct at[]){__VA_ARGS__}))
#define MHZ_MS(mhz,ms) ((mhz) * 1000ULL * (ms) * 1000)
#define G 2116
static void limits(void)
{
    /* Neither case may take a CPU offline or delay the next look. */
    strict = true; cur = 2116500;
    run(20, NULL);
    assert(!removals && lp_stats.skipped > 10 && !lp_stats.aborted);
    assert(log_[0].result == LP_SKIPPED && log_[0].why == TEGRA124_LP_LIMITS && !log_[0].retry);
    strict = false;
    pmin = 510000;
    run(20, NULL);
    assert(!removals && lp_stats.skipped > 10);
    pmin = 204000;
    latency = 100;
    run(20, NULL);
    assert(!removals && lp_stats.skipped > 10);
    latency = 2000000000;
}
int main(void)
{
    /* Nothing to do. The peak after the last hotplug must not end the attempt. */
    run(60, NULL);
    assert(attempts == 1 && removals == 3 && runs == 1 && lp_us > 50000000);
    assert(!logged && !lp_stats.aborted);

    /* Frequent short work asks for more than 408 MHz, yet fits. */
    run(60, load({10000,300000,MHZ_MS(408,5),1}));
    assert(runs == 1 && lp_us > 50000000 && !lp_stats.aborted);

    /* A job of 12 ms on G every few seconds takes longer but does not end a stay. */
    run(60, load({500000,2390000,MHZ_MS(1400,12),1}));
    assert(runs == 1 && lp_us > 48000000 && !lp_stats.aborted);

    /* Lasting work brings G back within the delay that a return itself costs. */
    run(25, load({15000000,0,MHZ_MS(G,3000),1}));
    assert(log_[0].why == TEGRA124_LP_DEMAND && log_[0].khz > 408000 && log_[0].stay > 6000);
    assert(log_[0].backlog >= LP_BACK_MS && log_[0].backlog < LP_BACK_MS + 30);
    /* The stay paid for itself, so this is neither an error nor a reason to wait. */
    assert(!log_[0].result && !log_[0].retry && !lp_stats.aborted);

    /* Three waiting threads need the other CPUs sooner. */
    run(25, load({15000000,0,MHZ_MS(G,2000),3}));
    unsigned many = log_[0].stay;
    run(25, load({15000000,0,MHZ_MS(G,2000),1}));
    assert(log_[0].waiting == 1 && many + 40 <= log_[0].stay);

    /* A job 35 ms after the last CPU went offline. Long work ends the attempt. */
    for (unsigned ms = 0; ms < 60; ms += 5) {
        run(8, load({6130000 + ms * 1000,0,MHZ_MS(G,3000),1}));
        assert(lp_stats.aborted == 1 && log_[0].why == TEGRA124_LP_DEMAND && log_[0].khz > 408000);
        assert(log_[0].result < 0 && log_[0].retry == 2000 && log_[0].total < 600);
        run(20, load({6130000 + ms * 1000,0,MHZ_MS(408,8),1}));
        assert(runs == 1 && !lp_stats.aborted && lp_us > 12000000);
    }
    /* Work that arrives during hotplug ends the attempt before the move to LP. */
    run(7, load({6060000,0,MHZ_MS(G,3000),1}));
    assert(removals == 3 && !runs && lp_stats.aborted == 1 && log_[0].why == TEGRA124_LP_DEMAND);
    assert(log_[0].result == -EBUSY && log_[0].khz == 2116500 && log_[0].load > LP_ENTER_LOAD);
    /* A peak that ends during hotplug leaves only a high rate behind. */
    run(20, load({6060000,0,MHZ_MS(G,40),1}));
    assert(runs == 1 && !lp_stats.aborted);
    /* Work that started just before the attempt keeps all CPUs online. */
    run(7, load({5990000,0,MHZ_MS(G,3000),1}));
    assert(!removals && !lp_stats.aborted && lp_stats.skipped == 1);
    assert(log_[0].result == LP_SKIPPED && log_[0].why == TEGRA124_LP_DEMAND);

    /* Long jobs that end every stay early must become rare attempts. */
    run(300, load({9000000,3000000,MHZ_MS(G,280),1}));
    assert(removals <= 3 * 12);
    /* Events leave at once, whatever the backlog allows. */
    at({10000000,KEY,0}, {10001000,MODE,0});
    run(12, NULL);
    assert(log_[0].why == TEGRA124_LP_INPUT && !log_[0].result && log_[0].back < 75);
    unsigned key = log_[0].stay;
    at({10000000,MIN_RATE,612000});
    run(12, NULL);
    assert(log_[0].why == TEGRA124_LP_LIMITS && log_[0].back < 75);
    pmin = 204000;
    /* Display work is visible before the backlight. 20 ms are one governor sample. */
    at({10000000,DISPLAY,1}, {10300000,SCREEN,1});
    run(12, load({9999000,0,MHZ_MS(408,200),1}));
    assert(log_[0].why == TEGRA124_LP_SCREEN && !log_[0].result && log_[0].back < 75);
    assert(log_[0].stay <= key + 25);
    /* The same during hotplug. No other CPU goes offline then. */
    at({6040000,DISPLAY,1});
    run(7, NULL);
    assert(removals < 3 && !runs && log_[0].result == LP_WITHDRAWN && log_[0].why == TEGRA124_LP_SCREEN);
    /* Display heads in use before the trip say nothing about the screen. */
    at({1000,DISPLAY,1});
    run(20, NULL);
    assert(runs == 1 && lp_us > 12000000);

    limits();

    /* Work of the trip itself is no demand, and idle time does not cover it. */
    struct lp_cause cause = {};
    for (unsigned own = 0; own < 2; own++) {
        runnable = 1;
        lp_work_reset();
        time_us += 50000;
        trip_thread.ran += own * 50000;
        assert(lp_covers(&cause) && cause.backlog_ms == (own ? 0 : 50));
        assert(cause.load == (own ? 0 : LP_PLLP_KHZ) && cause.waiting == 1);
    }

    /* Forced mode keeps treating every request above LP as a reason to return. */
    held = true;
    lp_busy = true;
    lp_mode = LP_MODE_ALWAYS;
    lp_target = LP_PLLP_KHZ;
    assert(!lp_request(510000, false, false) && !lp_target);
    /* A limit change neither revives a cancelled stay nor ends a covered one. */
    lp_mode = LP_MODE_AUTO;
    assert(!lp_request(510000, false, true));
    lp_work_reset();
    assert(lp_request(510000, false, false) == LP_PLLP_KHZ);
    assert(lp_request(510000, false, true) == LP_PLLP_KHZ);
    assert(!lp_request(510000, true, false));
    pmin = 510000;
    lp_target = LP_PLLP_KHZ;
    assert(!lp_request(510000, false, true));
    return 0;
}
"""


class LpAuto(unittest.TestCase):
    def test_policy(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        src = (self.kernel / "arch/arm/mach-tegra/cluster-tegra124.c").read_text()
        why = (self.kernel / "include/trace/events/tegra124_lp.h").read_text()
        self.assertRegex(src, r"(?m)^static unsigned int lp_mode;")
        code = (COMMON + why[why.index("enum tegra124_lp_why {"):why.index("};") + 3]
                + src[src.index("#define LP_PLLP_KHZ"):src.index("struct lp_point {")]
                + "static unsigned int lp_target, lp_override;\n"
                + src[src.index("static struct {\n\tunsigned int trips"):src.index("/* Until G runs")]
                + functions(src, "lp_note", "lp_because", "lp_ask") + MODEL
                + functions(src, "lp_stop_reason", "lp_display_get", "lp_display_put", "lp_dark",
                            "lp_work_reset", "lp_covers", "lp_request", "lp_share", "lp_load",
                            "lp_retry", "lp_unwind", "lp_alone", "lp_cancelled", "lp_probe",
                            "lp_trip", "lp_quiet", "lp_paid", "lp_enabled", "lp_thread")
                + CASES)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "auto"
            subprocess.run(["cc", "-std=gnu11", "-O1", "-Wall", "-Werror", "-fsanitize=undefined",
                            "-x", "c", "-", "-o", binary], input=code, text=True, check=True)
            subprocess.run([binary], check=True, timeout=30)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LpAuto.kernel = Path(sys.argv.pop(1))
    unittest.main()
