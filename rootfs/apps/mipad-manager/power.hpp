// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <charconv>
#include <filesystem>
#include <fstream>
#include <string>

// Helper exit codes are also returned by pkexec. Leave 126 and 127 to polkit.
enum class UpdateIssue {
    none = 0, low = 20, no_charge, unknown_charge, space, pending, device,
    download, integrity, changed, package, incompatible, busy, reboot, boot_layout, k0_app, k0_modules, k0_backup, k0_interrupted,
    k0_readonly, k0_kernel, k0_layout, k0_erase, k0_repair, k0_retry,
    k0_incompatible, k0_write, cancelled = 126, denied = 127
};

struct Battery {
    int percent = -1;
    bool connected = false;
    bool charging = false;

    UpdateIssue readiness() const {
        if (percent < 0 || percent > 100) return UpdateIssue::unknown_charge;
        if (percent >= 30 || (connected && charging)) return UpdateIssue::none;
        return connected ? UpdateIssue::no_charge : UpdateIssue::low;
    }
};

inline Battery read_battery(const std::filesystem::path &supplies = "/sys/class/power_supply") {
    auto read = [](const std::filesystem::path &file) {
        std::string value;
        std::getline(std::ifstream(file), value);
        return value;
    };
    auto number = [](const std::string &text, int fallback) {
        int value;
        auto end = text.data() + text.size();
        auto result = std::from_chars(text.data(), end, value);
        return result.ec == std::errc{} && result.ptr == end ? value : fallback;
    };
    Battery battery;
    std::error_code ec;
    for (std::filesystem::directory_iterator it(supplies, ec), end; !ec && it != end; it.increment(ec)) {
        const auto &path = it->path();
        auto type = read(path / "type");
        if (type == "Battery") {
            if (read(path / "present") == "0") continue;
            auto level = number(read(path / "capacity"), -1);
            if (level < 0 || level > 100) continue;
            battery.percent = level;
            // A charger may be online while the tablet draws more than it supplies.
            battery.charging = read(path / "status") == "Charging" &&
                               number(read(path / "current_now"), 0) > 0;
        } else if (type == "Mains" || type.rfind("USB", 0) == 0) {
            battery.connected |= read(path / "online") == "1";
        }
    }
    return ec ? Battery{} : battery;
}
