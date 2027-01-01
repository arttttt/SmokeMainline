# SPDX-License-Identifier: GPL-2.0-only
"""Replay TMP451 checked reads and CORE polling with simulated time and I/O."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def function(source, name):
    start = re.search(r"^static (?:int|void) " + name + r"\(", source, re.M).start()
    return source[start:source.index("\n}", start) + 2] + "\n"


class CheckedTemperature(unittest.TestCase):
    def test_remote_and_core_floor(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        lm90 = (self.kernel / "drivers/hwmon/lm90.c").read_text()
        names = ("LM90_REG_CONFIG1", "LM90_REG_CONVRATE", "LM90_MAX_CONVRATE_MS",
                 "LM90_REG_REMOTE_TEMPH", "LM90_REG_STATUS", "LM90_STATUS_BUSY",
                 "LM90_STATUS_ROPEN", "LM90_HAVE_EXTENDED_TEMP",
                 "LM90_HAVE_UNSIGNED_TEMP", "LM90_HAVE_EXT_UNSIGNED")
        macros = "".join(re.search(r"^#define " + name + r"\s+.*", lm90, re.M).group()
                         + "\n" for name in names)
        functions = "".join(function(lm90, name) for name in (
            "lm90_set_convrate", "lm90_read16", "lm90_temp_from_reg",
            "lm90_update_alarms_locked", "lm90_read_temp_checked", "lm90_resume"))
        tegra = self.kernel / "drivers/soc/tegra"
        thermal = re.sub(r"^#include .*\n", "", (tegra / "core-thermal.h").read_text(),
                         flags=re.M)
        pmc = (tegra / "pmc.c").read_text()
        conversion = re.search(r"^#define TEGRA_CORE_CONVERSION_MS\s+.*", pmc, re.M).group()
        polling = function(pmc, "tegra124_core_poll")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "checked"
            source = (MOCKS + macros + functions + thermal + CORE_MOCKS +
                      conversion + "\n" + polling + TEST)
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-x", "c", "-",
                            "-o", binary], input=source, text=True, check=True)
            subprocess.run([binary], check=True)


MOCKS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef int16_t s16;
typedef uint32_t u32;
typedef int64_t ktime_t;
enum { tmp451 = 1 };
struct device_node { int unused; };
struct work_struct { int unused; };
struct delayed_work { struct work_struct work; };
struct i2c_client { int irq, reg[256]; };
struct lm90_data {
    struct i2c_client *client;
    int kind, config, max_convrate, reg_remote_ext, flags, resolution;
    unsigned int update_interval;
    bool shutdown, remote_fault, alarms_valid;
    u8 reg_status2, config_orig;
    u16 alarms, current_alarms, alert_alarms;
    unsigned long alarms_updated;
    ktime_t checked_since;
    void *hwmon_dev;
};
struct device { struct lm90_data *data; };

static ktime_t now_ns;
static int enabled, reads;
#define jiffies ((unsigned long)(now_ns / 1000000))
#define time_before(a, b) ((long)((a) - (b)) < 0)
#define time_after(a, b) time_before(b, a)
#define time_after_eq(a, b) (!time_before(a, b))
#define msecs_to_jiffies(ms) ((unsigned long)(ms))
#define ktime_get() now_ns
#define ktime_before(a, b) ((a) < (b))
#define ktime_add_ms(t, ms) ((t) + (ms) * 1000000LL)
#define enable_irq(irq) (++enabled)
#define guard(lock) (void)
#define scoped_guard(lock, ptr) if ((void)(ptr), true)
#define BIT(x) (1UL << (x))
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define DIV_ROUND_UP(x, y) (((x) + (y) - 1) / (y))
#define DIV_ROUND_CLOSEST(x, y) (((x) + (y) / 2) / (y))
#define dev_get_drvdata(dev) ((dev)->data)
#define lm90_read_reg(client, addr) (reads++, (client)->reg[addr])
#define lm90_write_convrate(data, rate) ((data)->client->reg[LM90_REG_CONVRATE] = (rate), 0)
#define lm90_update_confreg(data, config) assert(false)
#define dev_dbg(...) ((void)0)
#define schedule_work(work) ((void)0)
#define schedule_delayed_work(work, delay) ((void)0)
#define cancel_delayed_work(work) ((void)0)
"""

CORE_MOCKS = r"""
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define to_delayed_work(work) container_of(work, struct delayed_work, work)
#define queue_delayed_work(wq, work, delay) (poll_delay = (delay))
#define mod_delayed_work(wq, work, delay) (++timeouts_queued)

struct tegra_core_supply {
    struct tegra_core_thermal thermal;
    int lock;
    unsigned int step_uv, minimum_uv, client_uv, selected_uv;
    bool sleeping, handoff;
};

static int tegra_core_update_floor(struct tegra_core_supply *s)
{
    unsigned int cold_uv = tegra_core_floor(&s->thermal, jiffies);

    s->selected_uv = max(max(s->minimum_uv, s->client_uv), cold_uv);
    return 0;
}

static struct device *sensor_dev;
static ktime_t read_delay;
static unsigned long poll_delay;
static int observed_status, observed_temp, timeouts_queued;

static int hwmon_read_temp_checked(struct device_node *sensor, int channel,
                                   unsigned int max_ms, int *temp)
{
    int ret = lm90_read_temp_checked(sensor_dev, channel, max_ms, temp);

    now_ns += read_delay;
    return ret;
}

#define trace_tegra124_core_floor(sensor, channel, temp, status, level, uv, client, min, err) \
    do { assert(!(err)); observed_status = (status); observed_temp = (temp); } while (0)
"""

TEST = r"""
static struct i2c_client client = { .reg = { [LM90_REG_REMOTE_TEMPH] = 21 } };
static struct lm90_data sensor = {
    .client = &client, .kind = tmp451, .resolution = 12, .reg_remote_ext = 0x10,
    .flags = LM90_HAVE_UNSIGNED_TEMP, .max_convrate = 9,
};
static struct device dev = { &sensor };

static void test_checked(void)
{
    int temp = -1;
    #define sample(ms) lm90_read_temp_checked(&dev, 1, ms, &temp)

    assert(!lm90_set_convrate(&client, &sensor, 500) && client.reg[4] == 5);
    now_ns = 1000999999;
    assert(sample(500) == -ESTALE && temp == 21000);
    for (int irq = 0; irq <= 1; irq++) {
        client.irq = irq;
        reads = enabled = 0;
        assert(!lm90_resume(&dev) && enabled == irq && !reads);
        temp = -1;
        assert(sample(500) == -EAGAIN && temp == -1);
        now_ns += 499999999;
        assert(sample(500) == -EAGAIN && temp == -1);
        now_ns++;
        assert(sample(500) == -ESTALE && temp == 21000);
    }

    /* A stopped ADC with normal status is indistinguishable here. */
    for (int i = 0; i < 10; i++) {
        now_ns += 500000000;
        assert(sample(500) == -ESTALE && temp == 21000);
    }
    client.reg[1] = 20;
    client.reg[0x10] = 0xf0;
    assert(sample(500) == -ESTALE && temp == 20937);
    client.reg[0x10] = -EIO;
    assert(sample(500) == -EIO);
    client.reg[0x10] = 0;
    client.reg[LM90_REG_STATUS] = -EIO;
    assert(sample(500) == -EIO);
    client.reg[LM90_REG_STATUS] = 0;
    sensor.remote_fault = true;
    assert(sample(500) == -ENODATA);
    assert(sample(500) == -ESTALE && temp == 20000);

    client.reg[3] = 0x40;
    assert(sample(500) == -ENODATA);
    client.reg[3] = 0;
    client.reg[4] = 4;
    assert(sample(500) == -ERANGE);
    assert(!lm90_set_convrate(&client, &sensor, 31) && client.reg[4] == 9);
    now_ns += 31999999;
    assert(sample(31) == -ERANGE && sample(32) == -EAGAIN);
    now_ns++;
    assert(sample(32) == -ESTALE && temp == 20000);
}

static void test_core_poll(unsigned int board_min_uv, unsigned long interval)
{
    struct tegra_core_supply supply = {
        .thermal = {
            .uv = 950000, .cold_mc = 20000, .release_mc = 21000,
            .channel = 1, .poll_ms = 10000,
        },
        .minimum_uv = board_min_uv, .client_uv = 900000, .step_uv = 10000,
    };
    struct tegra_core_thermal *thermal = &supply.thermal;
    struct work_struct *poll = &thermal->poll.work;

    sensor_dev = &dev;
    client.reg[LM90_REG_REMOTE_TEMPH] = 20;
    assert(!lm90_set_convrate(&client, &sensor, 500));
    now_ns += 500000000;
    tegra124_core_poll(poll);
    assert(observed_status == -ESTALE && observed_temp == 20000);
    assert(!thermal->warm && supply.selected_uv == 950000);
    assert(poll_delay == interval);

    /* A progressing ADC and a stuck remote result can return the same data. */
    client.reg[LM90_REG_REMOTE_TEMPH] = 21;
    for (int i = 0; i < 6; i++) {
        client.reg[LM90_REG_STATUS] = i == 1 ? LM90_STATUS_BUSY : 0;
        tegra124_core_poll(poll);
        assert(observed_status == -ESTALE && observed_temp == 21000);
        assert(!thermal->warm && supply.selected_uv == 950000);
        now_ns += interval * 1000000LL;
    }

    read_delay = interval * 1000000LL;
    tegra124_core_poll(poll);
    assert(observed_status == -ETIMEDOUT && !thermal->warm);
    assert(supply.selected_uv == 950000);
    read_delay = 0;
    client.reg[LM90_REG_STATUS] = LM90_STATUS_ROPEN;
    tegra124_core_poll(poll);
    assert(observed_status == -ENODATA && !thermal->warm);
    assert(supply.selected_uv == 950000);
    client.reg[LM90_REG_STATUS] = -EIO;
    tegra124_core_poll(poll);
    assert(observed_status == -EIO && !thermal->warm);
    assert(supply.selected_uv == 950000);
    client.reg[LM90_REG_STATUS] = 0;
    tegra124_core_poll(poll);
    assert(observed_status == -ESTALE && observed_temp == 21000);
    assert(!thermal->warm && supply.selected_uv == 950000);

    /* The PMC invalidates its observation and the TMP451 restarts its wait. */
    supply.sleeping = true;
    thermal->generation++;
    thermal->warm = false;
    reads = 0;
    tegra124_core_poll(poll);
    assert(!reads);
    assert(!lm90_resume(&dev));
    supply.sleeping = false;
    now_ns += 499999999;
    tegra124_core_poll(poll);
    assert(observed_status == -EAGAIN && !thermal->warm);
    assert(supply.selected_uv == 950000);
    now_ns++;
    tegra124_core_poll(poll);
    assert(observed_status == -ESTALE && observed_temp == 21000);
    assert(!thermal->warm && supply.selected_uv == 950000);
    assert(!timeouts_queued);
}

int main(void)
{
    test_checked();
    test_core_poll(900000, 500);
    test_core_poll(950000, 10000);
}
"""


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_core_tmp451.py path-to-applied-linux")
    CheckedTemperature.kernel = Path(sys.argv.pop())
    unittest.main(verbosity=2)
