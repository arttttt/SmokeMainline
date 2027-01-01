# SPDX-License-Identifier: GPL-2.0-only
"""Run the applied Tegra124 trip thread with scripted events and virtual jiffies."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def functions(src, *names):
    result = ""
    for name in names:
        start = re.search(r"^static (?:bool|void|int) " + name + r"\(", src, re.M).start()
        result += src[start:src.index("\n}", start) + 2] + "\n"
    return result


COMMON = r"""
#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef uint64_t u64, ktime_t;
typedef int64_t s64;
static u64 ticks;
#define DEFINE_SPINLOCK(name) int name
#define lp_because(why) ((void)0)
#define trace_tegra124_lp_trip(...) ((void)0)
#define jiffies_to_msecs(j) (j)
static struct task_struct *const current;
#ifndef EUCLEAN
#define EUCLEAN 117
#endif
#define HZ 1000
#define BIT(i) (1UL << (i))
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v,x) ((v) = (x))
#define smp_mb__before_atomic() ((void)0)
#define smp_store_mb(v,x) WRITE_ONCE(v,x)
#define smp_store_release(p,x) (*(p) = (x))
#define set_bit(i,p) (*(p) |= BIT(i))
static bool defer_resume;
#define clear_bit(i,p) do { \
    if ((i) != LP_STOP_SLEEP || !defer_resume) *(p) &= ~BIT(i); \
} while (0)
#define test_and_clear_bit(i,p) ({ bool was = *(p) & BIT(i); clear_bit(i,p); was; })
#define ktime_get() ticks
#define get_jiffies_64() ticks
#define ktime_add_ms(t,d) ((t)+(d))
#define ktime_before(t,d) ((t)<(d))
#define ktime_ms_delta(t,b) ((t)-(b))
#define ktime_sub(t,b) ((t)-(b))
#define ktime_to_ns(t) ((t)*1000000)
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define wake_up_all(q) ((void)0)
#define pr_err(...) ((void)0)
#define sched_set_fifo_low(t) ((void)0)
#define DECLARE_WAIT_QUEUE_HEAD(q) int q __attribute__((unused))
struct kernel_param { unsigned *arg; };
#define param_set_uint_minmax(s,p,a,b) (*((p)->arg) = *(s)-'0', 0)
"""

MODEL = r"""
enum event { OFF, AUTO, ON, SLEEP, RESUME, REBOOT, KEY, RESUME_START, RESUME_END, REVOKE, ZERO, END };
struct event_at { u64 time; enum event what; };
static struct event_at events[40];
static unsigned wake_delay, park_delay, lp_running;
static unsigned next, waits, nr, removed, added, online, holds;
static u64 attempts[32];
static int result[32];
static bool blocked, screen_on;
static jmp_buf done;
static void mode(unsigned n)
{
    char value[] = { '0'+n, 0 };
    assert(!lp_mode_set(value, &(struct kernel_param){&lp_mode}));
}
static void dispatch(void)
{
    struct event_at e = events[next++];
    assert(e.time >= ticks);
    ticks = e.time;
    switch (e.what) {
    case OFF: case AUTO: case ON: mode(e.what); break;
    case SLEEP: lp_ask(LP_STOP_SLEEP); break;
    case RESUME: lp_resume(); break;
    case RESUME_START:
        assert(!lp_busy);
        lp_ask(LP_STOP_SLEEP);
        defer_resume = true;
        lp_resume();
        defer_resume = false;
        assert(lp_stop == (BIT(LP_STOP_SLEEP) | BIT(LP_STOP_LEAVE)));
        break;
    case RESUME_END:
        assert(lp_stop == BIT(LP_STOP_SLEEP));
        clear_bit(LP_STOP_SLEEP, &lp_stop);
        break;
    case REVOKE: assert(lp_running); lp_leave(); break;
    case ZERO: assert(lp_running); lp_target = 0; break;
    case REBOOT: lp_ask(LP_STOP_REBOOT); break;
    case KEY: lp_ask(LP_STOP_LEAVE); break;
    case END: assert(!lp_busy && !blocked); longjmp(done, 1);
    }
}
#define wait_event_idle(q,cond) do { \
    while (!(cond)) dispatch(); \
    if (events[next].time == ticks && events[next].what == RESUME_START) dispatch(); \
} while (0)
#define wait_event_idle_timeout(q,cond,d) ({ \
    u64 end = ticks + (d); \
    if (lp_busy) { \
        assert(blocked && online == 1 && lp_running && (d) == 150); \
        end += wake_delay; \
    } else assert(++waits < 100 && (d) >= HZ); \
    while (!(cond) && events[next].time <= end && \
           events[next].what != RESUME_START) dispatch(); \
    if (!(cond)) ticks = end; \
    !!(cond); \
})

enum fault { OK, GPU_STOP, GPU_ERROR, REMOVE_STOP, REMOVE_ABA, REMOVE_PM,
             REMOVE_FAIL, SCREEN, DISABLE_STOP, VETO, RAIL_FAIL, RESOURCE,
             CLOCK_PUT, RAIL_PUT, CORE_PUT, POLICY_PUT, QOS_PUT, ADD_FAIL };
static enum fault fault;
static bool lp_cool(void)
{
    assert(lp_busy && !blocked && online == 15 && nr < 32);
    attempts[nr++] = ticks;
    return result[nr-1] != -ERANGE;
}
static unsigned lp_load(unsigned scale) { return 0; }
/* test_lp_auto.py runs the policy with work to do. */
#define lp_probe(mode,samples) 0
#define lp_work_reset() ((void)0)
#define lp_display_get() ((void)lp_work, (void)lp_heads, (void)lp_cause_lock)
#define lp_display_put() ((void)0)
#define lp_dark() lp_screen_off()
#define clamp(v,l,h) min(max(v,l),h)
#define MSEC_PER_SEC 1000
#define lp_screen_off() (!screen_on)
#define lp_core_init() 0
#define lp_get_points(khz) 0
#define clk_put(clk) ((void)0)
#define PM_QOS_MAX_FREQUENCY_DEFAULT_VALUE (-1)
#define dev_pm_qos_update_request(req,v) ((v) == -1 && fault == QOS_PUT ? -EIO : 1)
struct device { int dummy; } gpu;
static struct { struct device *dev; } lp_gpu_qos = {&gpu};
#define lp_gpu_limits(dev) true
#define lp_guard_status(khz,until,retry) (-EIO)
#define tegra124_actmon_lp_check(khz,uv) ((void)(uv), -EIO)
static int lp_gpu_sample(struct device *unused, bool *transition)
{
    *transition = false;
    if (fault == GPU_STOP || fault == GPU_ERROR || fault == QOS_PUT)
        mode(OFF);
    return fault == GPU_ERROR ? -EIO : 0;
}
struct cpumask { unsigned bits; };
#define cpumask_clear(p) ((p)->bits = 0)
#define cpumask_set_cpu(i,p) ((p)->bits |= BIT(i))
#define for_each_present_cpu(i) for ((i)=0; (i)<4; ++(i))
#define for_each_cpu(i,p) for_each_present_cpu(i) if ((p)->bits & BIT(i))
#define cpu_online(i) (online & BIT(i))
#define num_online_cpus() __builtin_popcount(online)
#define msleep(t) (ticks += (t))
static int remove_cpu(unsigned i)
{
    assert(lp_busy && !blocked && cpu_online(i));
    removed++;
    if (i == 1 && fault == REMOVE_ABA) { mode(OFF); mode(ON); fault = OK; }
    if (i == 2 && fault == REMOVE_PM) lp_ask(LP_STOP_SLEEP);
    if (i == 1 && fault == SCREEN) screen_on = true;
    if (i == 2 && (fault == REMOVE_STOP || fault == REMOVE_FAIL || fault == ADD_FAIL))
        mode(OFF);
    if (i == 2 && fault == REMOVE_FAIL) return -ECANCELED;
    online &= ~BIT(i);
    return 0;
}
static int add_cpu(unsigned i)
{
    assert(!blocked && !cpu_online(i));
    if (i == 1 && fault == ADD_FAIL) return -EBUSY;
    added++;
    online |= BIT(i);
    return 0;
}
static void cpu_hotplug_disable(void)
{
    assert(!blocked && online == 1);
    blocked = true;
    if (fault == DISABLE_STOP) mode(OFF);
}
#define cpu_hotplug_enable() (blocked = false)
static bool lp_slow, lp_fast;
static struct { unsigned khz, level; } lp_point = {LP_PLLP_KHZ, 1}, lp_other;
#define tegra124_cpufreq_lp_hold(...) (++holds, result[nr-1])
#define tegra124_cpufreq_lp_release() (fault == POLICY_PUT ? -EIO : 0)
#define cpu_latency_qos_update_request(...) ((void)0)
#define tegra124_pmc_core_ready() true
#define pm_runtime_suspended(dev) false
#define tegra124_pmc_core_confirm(uv) 0
#define dev_pm_genpd_set_performance_state(dev,l) (!(l) && fault == CORE_PUT ? -EIO : 0)
#define tegra124_crail_get(r) 0
#define tegra124_cclk_get() 0
#define tegra124_cclk_enter() 0
#define lp_dfll_start() ((void)0)
#define tegra124_cclk_put() (fault == CLOCK_PUT ? -EIO : 0)
#define tegra124_crail_put(r) (fault == RAIL_PUT ? -EIO : 0)
#define lp_dog(ms) ((void)0)
#define lp_fatal(msg,err) assert(false)
#define usleep_range(lo,hi) assert(false)
#define tegra124_crail_on(r) 0
#define tegra124_crail_ready(r) true
#define tegra124_crail_off(r,v,data) rail_off(v,data)
static int rail_off(bool (*veto)(void *), void *data)
{
    if (fault == RESOURCE) lp_leave();
    else if (fault != OK) mode(OFF);
    if (fault == RAIL_FAIL) return -ECANCELED;
    return veto(data) ? -ECANCELED : 0;
}
#define lp_run() lp_power_off(ticks + 250)
#define msecs_to_jiffies(ms) (ms)
#define lp_set_rate(khz,d) (lp_running = (khz), 0)
#define tegra124_cpufreq_lp_allowed(khz) true
#define tegra124_cclk_lp_valid(...) true
#define tegra124_cpufreq_lp_bridge() ((void)0)
#define tegra124_cclk_lp_park() (ticks += park_delay, 0)
#define lp_guard(start,d,delay) (*(d) = ticks + 250, 0)
"""

CASES = r"""
static void run(enum fault f)
{
    fault = f;
    ticks = lp_mode = lp_stop = nr = waits = next = removed = added = holds = 0;
    screen_on = false;
    online = 15;
    memset(&lp_stats, 0, sizeof(lp_stats));
    if (!setjmp(done)) lp_thread(NULL);
    assert(!blocked && !lp_busy && online == (f == ADD_FAIL ? 13 : 15));
    assert(f == ADD_FAIL || removed == added + (f == REMOVE_FAIL));
    memset(result, 0, sizeof(result));
}
#define script(...) memcpy(events, (struct event_at[]){__VA_ARGS__}, \
                           sizeof((struct event_at[]){__VA_ARGS__}))
int main(void)
{
    assert(lp_mode == LP_MODE_OFF);
    script({300000, END});
    run(OK);
    assert(!waits && !nr);

    /* First three VOquickB markers relative to 2558.709062, rounded to ms.
     * End the second request after the same duration as the first. */
    script({0, ON}, {1643, OFF}, {2399, ON}, {4043, OFF}, {5000, END});
    run(OK);
    assert(nr == 2 && attempts[0] == 1000 && attempts[1] == 3399);
    assert(lp_stats.trips == 2 && !lp_stats.aborted && !lp_stats.error);

    /* Stop and restart only one tick before the stale timeout. */
    script({0, ON}, {999, OFF}, {999, ON}, {2050, OFF}, {3000, END});
    run(OK);
    assert(nr == 1 && attempts[0] == 1999 && waits == 2);

    /* VOmidA ask/stop pairs, relative to 2696.801 s. */
    const unsigned mid[] = {
        0,3642, 4402,8045, 8800,12441, 13200,16841,
        17603,21248, 22003,25648, 26405,30044, 30803,34449,
        52813,56457, 57212,60857, 61611,65254, 66012,69654,
        105627,109270, 110025,113671, 114427,118067, 118825,122468
    };
    for (int i = 0; i < 32; i++)
        events[i] = (struct event_at){mid[i], i%2 ? OFF : ON};
    events[32] = (struct event_at){123000, END};
    run(OK);
    assert(nr == 16 && waits == 16 && lp_stats.trips == 16 && !lp_stats.aborted);
    for (int i = 0; i < 16; i++) assert(attempts[i] == mid[2*i] + HZ);

    script({0, ON}, {990, OFF}, {991, ON}, {1500, KEY}, {1600, SLEEP},
           {60000, RESUME}, {61100, SLEEP}, {62000, RESUME},
           {62500, REBOOT}, {90000, END});
    run(OK);
    assert(nr == 1 && attempts[0] == 61000 && waits == 5 && !lp_stats.aborted);

    /* Repeated mode changes cannot turn off resource or thermal backoff. */
    script({0, ON}, {1200, OFF}, {1300, ON}, {4000, OFF}, {4100, ON},
           {8000, OFF}, {8300, ON}, {15100, OFF}, {16000, END});
    result[0] = -ERANGE; result[1] = -EBUSY; result[2] = -EAGAIN;
    run(OK);
    assert(nr == 4 && attempts[1] == 3000 && attempts[2] == 7000 && attempts[3] == 15000);
    assert(lp_stats.aborted == 3 && !lp_stats.error && lp_stats.trips == 1);

    script({0, ON}, {1500, OFF}, {60000, ON}, {61100, OFF}, {62000, END});
    result[0] = -EBUSY;
    run(OK);
    assert(nr == 2 && attempts[1] == 61000 && waits == 3);

    script({0, ON}, {1500, OFF}, {1600, ON}, {3300, OFF}, {3400, ON}, {100000, END});
    result[0] = result[1] = result[2] = -EIO;
    run(OK);
    assert(nr == 3 && lp_stats.aborted == 3 && lp_mode == OFF && lp_stats.error == -EIO);

    for (int e = REVOKE; e <= ZERO; e++) {
        /* Timely returns back off without switching off the mode. */
        script({0, ON}, {1150, e}, {3300, e}, {7450, e}, {15000, END});
        run(OK);
        assert(nr == 3 && lp_stats.aborted == 3 && lp_stats.error == -ECANCELED);
        assert(lp_mode == ON && waits == 4);

        /* Add 110 ms to the 150 ms idle interval at wakeup or parking. */
        for (int late = 0; late < 2; late++) {
            wake_delay = late ? 110 : 0;
            park_delay = late ? 0 : 110;
            script({0, ON}, {1150 + wake_delay, e}, {3410 + wake_delay, e},
                   {7670 + wake_delay, e}, {15000, END});
            run(OK);
            assert(nr == 3 && attempts[1] == 3260 && attempts[2] == 7520);
            assert(lp_stats.trips == 3 && lp_stats.aborted == 3);
            assert(lp_stats.error == -ETIMEDOUT && lp_mode == OFF && waits == 3);
        }
        wake_delay = park_delay = 0;
    }

    /* Keep the retry limit even when mode is rewritten after a long pause. */
    for (unsigned i = 0; i < 7; ++i) result[i] = -EBUSY;
    script({0, ON}, {64000, OFF}, {65000, ON}, {182000, END});
    run(OK);
    assert(nr == 7 && attempts[5] == 63000 && attempts[6] == 123000);

    script({0, ON}, {2100, OFF}, {2500, END});
    run(REMOVE_ABA);
    assert(nr == 2 && attempts[1] == 2000 && removed == 4 && holds == 1 && !lp_stats.aborted);

    script({0, AUTO}, {8000, END});
    run(SCREEN);
    assert(nr == 1 && attempts[0] == 6000 && removed == 1 && !holds && !lp_stats.aborted);

    /* PM starts after lp_enabled() and resumes while LEAVE is consumed.
     * Both orderings must discard the five pre-suspend windows. */
    script({0, AUTO}, {5000, SLEEP}, {5000, RESUME}, {11100, OFF}, {12000, END});
    run(OK);
    assert(nr == 1 && attempts[0] == 11000);
    script({0, AUTO}, {5000, RESUME_START}, {5000, RESUME_END}, {11100, OFF}, {12000, END});
    run(OK);
    assert(nr == 1 && attempts[0] == 11000);

    /* A withdrawal during preparation must preserve the previous fault. */
    script({0, ON}, {4000, END});
    result[0] = -ERANGE;
    run(GPU_STOP);
    assert(nr == 2 && lp_stats.error == -ERANGE && lp_stats.aborted == 1);

    script({0, ON}, {5000, END});
    run(GPU_STOP);
    assert(!removed && !lp_stats.aborted);
    run(REMOVE_STOP);
    assert(removed == 2 && !holds && !lp_stats.aborted);
    run(REMOVE_PM);
    assert(removed == 2 && !holds && !lp_stats.aborted && waits == 1);
    run(DISABLE_STOP);
    assert(removed == 3 && !holds && !lp_stats.aborted);
    run(VETO);
    assert(holds == 1 && !lp_stats.trips && !lp_stats.aborted);
    run(GPU_ERROR);
    assert(!removed && lp_stats.error == -EIO && lp_stats.aborted == 1);
    run(REMOVE_FAIL);
    assert(added == 1 && lp_stats.error == -ECANCELED && lp_stats.aborted == 1);
    run(RAIL_FAIL);
    assert(lp_stats.error == -ECANCELED && lp_stats.aborted == 1);
    for (int f = CLOCK_PUT; f <= ADD_FAIL; ++f) {
        run(f);
        assert(lp_stats.error == -EIO && lp_stats.aborted == 1);
    }
    run(RESOURCE);
    assert(nr == 2 && attempts[1] == 3000 && lp_stats.aborted == 2);
    assert(lp_stats.error == -ECANCELED);
    return 0;
}
"""


class LpWait(unittest.TestCase):
    def test_thread(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        src = (self.kernel / "arch/arm/mach-tegra/cluster-tegra124.c").read_text()
        why = (self.kernel / "include/trace/events/tegra124_lp.h").read_text()
        why = why[why.index("enum tegra124_lp_why {"):why.index("};") + 3]
        code = (COMMON + why + src[src.index("#define LP_PLLP_KHZ"):src.index("struct lp_point {")]
                + "static unsigned int lp_target;\n"
                + src[src.index("static struct {\n\tunsigned int trips"):src.index("/* Until G runs")]
                + functions(src, "lp_stop_reason", "lp_veto", "lp_ask", "lp_leave",
                            "lp_mode_set", "lp_resume")
                + MODEL + functions(src, "lp_gpu_status", "lp_gpu_check", "lp_retry", "lp_step", "lp_park",
                                    "lp_wake", "lp_stay", "lp_power_off", "lp_unwind",
                                    "lp_with_clocks", "lp_with_core", "lp_alone", "lp_add_cpus",
                                    "lp_cancelled", "lp_trip", "lp_quiet", "lp_paid", "lp_enabled", "lp_thread")
                + CASES)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "thread"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-x", "c",
                            "-", "-o", binary], input=code, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        LpWait.kernel = Path(sys.argv.pop(1))
    unittest.main()
