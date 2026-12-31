# SPDX-License-Identifier: GPL-2.0-only
"""Replay TMP451 checked reads from the applied kernel with fake time and I/O."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


def function(source, name):
    start = source.index("static int " + name + "(")
    return source[start:source.index("\n}", start) + 2] + "\n"


class CheckedTemperature(unittest.TestCase):
    def test_remote(self):
        if not hasattr(self, "kernel"):
            self.skipTest("supply the path to the applied kernel")
        lm90 = (self.kernel / "drivers/hwmon/lm90.c").read_text()
        names = ("LM90_REG_CONFIG1", "LM90_REG_CONVRATE", "LM90_MAX_CONVRATE_MS",
                 "LM90_REG_REMOTE_TEMPH", "LM90_HAVE_EXTENDED_TEMP",
                 "LM90_HAVE_UNSIGNED_TEMP", "LM90_HAVE_EXT_UNSIGNED")
        macros = "".join(re.search(r"^#define " + name + r"\s+.*", lm90, re.M).group()
                         + "\n" for name in names)
        functions = "".join(function(lm90, name) for name in (
            "lm90_set_convrate", "lm90_read16", "lm90_temp_from_reg",
            "lm90_read_temp_checked", "lm90_resume"))
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "checked"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-x", "c",
                            "-", "-o", binary], input=MOCKS + macros + functions + TEST,
                           text=True, check=True)
            subprocess.run([binary], check=True)


MOCKS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef int16_t s16;
typedef uint32_t u32;
typedef int64_t ktime_t;
enum { tmp451 = 1 };
struct i2c_client { int irq, reg[256]; };
struct lm90_data {
    struct i2c_client *client;
    int kind, config, max_convrate, reg_remote_ext, flags, resolution;
    unsigned int update_interval;
    bool shutdown, remote_fault;
    ktime_t checked_since;
    void *hwmon_dev;
};
struct device { struct lm90_data *data; };

static ktime_t now;
static int enabled, status, reads;
#define ktime_get() now
#define ktime_before(a, b) ((a) < (b))
#define ktime_add_ms(t, ms) ((t) + (ms) * 1000000LL)
#define enable_irq(irq) (++enabled)
#define guard(lock) (void)
#define BIT(x) (1UL << (x))
#define DIV_ROUND_UP(x, y) (((x) + (y) - 1) / (y))
#define DIV_ROUND_CLOSEST(x, y) (((x) + (y) / 2) / (y))
#define dev_get_drvdata(dev) ((dev)->data)
#define lm90_read_reg(client, addr) (reads++, (client)->reg[addr])
#define lm90_write_convrate(data, rate) ((data)->client->reg[LM90_REG_CONVRATE] = (rate), 0)
#define lm90_update_alarms_locked(data, force) (assert(force), status)
"""

TEST = r"""
int main(void)
{
    struct i2c_client client = { .reg = { [1] = 21 } };
    struct lm90_data sensor = {
        .client = &client, .kind = tmp451, .resolution = 12, .reg_remote_ext = 0x10,
        .flags = LM90_HAVE_UNSIGNED_TEMP, .max_convrate = 9,
    };
    struct device dev = { &sensor };
    int temp = -1;
    #define sample(ms) lm90_read_temp_checked(&dev, 1, ms, &temp)

    assert(!lm90_set_convrate(&client, &sensor, 500) && client.reg[4] == 5);
    now = 1000999999;
    assert(!sample(500) && temp == 21000);
    for (int irq = 0; irq <= 1; irq++) {
        client.irq = irq;
        reads = enabled = 0;
        assert(!lm90_resume(&dev) && enabled == irq && !reads);
        temp = -1;
        assert(sample(500) == -EAGAIN && temp == -1);
        now += 499999999;
        assert(sample(500) == -EAGAIN && temp == -1);
        now++;
        assert(!sample(500) && temp == 21000);
    }

    /* A stopped ADC with normal status is indistinguishable here. */
    for (int i = 0; i < 10; i++) {
        now += 500000000;
        assert(!sample(500) && temp == 21000);
    }
    client.reg[1] = 20;
    client.reg[0x10] = 0xf0;
    assert(!sample(500) && temp == 20937);
    client.reg[0x10] = -EIO;
    assert(sample(500) == -EIO);
    client.reg[0x10] = 0;
    status = -EIO;
    assert(sample(500) == -EIO);
    status = 0;
    sensor.remote_fault = true;
    assert(sample(500) == -ENODATA);
    assert(!sample(500) && temp == 20000);

    client.reg[3] = 0x40;
    assert(sample(500) == -ENODATA);
    client.reg[3] = 0;
    client.reg[4] = 4;
    assert(sample(500) == -ERANGE);
    assert(!lm90_set_convrate(&client, &sensor, 31) && client.reg[4] == 9);
    now += 31999999;
    assert(sample(31) == -ERANGE && sample(32) == -EAGAIN);
    now++;
    assert(!sample(32) && temp == 20000);
}
"""


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_core_tmp451.py path-to-applied-linux")
    CheckedTemperature.kernel = Path(sys.argv.pop())
    unittest.main(verbosity=2)
