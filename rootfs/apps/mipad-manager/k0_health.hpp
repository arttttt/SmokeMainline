// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_device.hpp"
#include <linux/watchdog.h>
#include <time.h>

namespace k0 {
inline bool in_time() {
    struct timespec time{};
    return clock_gettime(CLOCK_BOOTTIME, &time) == 0 && time.tv_sec < 90;
}

// The trial initramfs disables systemd's runtime feeder for this boot.
// Do not set a timeout, stop the timer, or write the magic close character.
struct Guard {
    File watchdog;
    Guard() : watchdog("/dev/watchdog0", O_WRONLY) {
        int seconds = 0;
        struct watchdog_info info{};
        check(in_time() && !ioctl(watchdog.fd, WDIOC_GETSUPPORT, &info) &&
              string(reinterpret_cast<char *>(info.identity), 14) == "Tegra Watchdog" &&
              (info.options & WDIOF_MAGICCLOSE) && !ioctl(watchdog.fd, WDIOC_GETTIMEOUT, &seconds) &&
              seconds == 30 && read_text("/sys/class/watchdog/watchdog0/firmware_timeout") == "30",
              "no inherited k0 watchdog");
    }
    void ping() const {
        int dummy = 0;
        check(in_time() && !ioctl(watchdog.fd, WDIOC_KEEPALIVE, &dummy), "k0 boot deadline");
    }
};

inline bool services(bool dev) {
    for (auto service : {"dbus.service", "systemd-logind.service",
                         dev ? "multi-user.target" : "display-manager.service"}) {
        // Only fixed system unit names. Each must independently be active.
        string cmd = "/usr/bin/systemctl --quiet is-active " + string(service);
        if (std::system(cmd.c_str()) != 0) return false;
    }
    return true;
}

inline unsigned accept(View key) {
    auto boot = running();
    Guard guard;
    while (!services(boot.dev)) {
        guard.ping();
        sleep(2);
    }
    guard.ping();
    Device store(in_time);
    auto sequence = confirm(store, key, boot, [&] {
        root_check(partition("UDA"));
        if (!services(boot.dev)) return false;
        guard.ping();
        return in_time();
    });
    store.finish();
    return sequence;
}
} // namespace k0
