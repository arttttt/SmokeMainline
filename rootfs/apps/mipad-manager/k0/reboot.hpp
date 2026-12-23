// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../core/paths.hpp"
#include "store.hpp"
#include <fstream>

namespace k0 {
inline const path awaiting = paths::data / "k0-reboot";

inline bool valid_boot_id(View id) {
    if (id.size() != 36) return false;
    for (size_t i = 0; i < id.size(); ++i) {
        bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? id[i] != '-' : View("0123456789abcdef").find(id[i]) == View::npos) return false;
    }
    return true;
}

inline string boot_id() {
    string id;
    std::getline(std::ifstream("/proc/sys/kernel/random/boot_id"), id);
    check(valid_boot_id(id), "invalid boot ID");
    return id;
}

// K0BR identifies the running kit and plan. It can still match after
// writing a different loader in the same Linux session.
struct BootReceipt {
    string session, partition_hash, binding;
    bool update;

    static string bind(View identity, View pin, View plan) {
        return hex(digest(digest(identity) + digest(pin) + digest(plan)));
    }

    string encode() const {
        return session + (update ? "U" : "I") + partition_hash + binding;
    }
    static BootReceipt parse(const string &bytes) {
        check(bytes.size() == 165 && (bytes[36] == 'I' || bytes[36] == 'U') &&
              valid_boot_id(View(bytes).substr(0, 36)) &&
              bytes.find_first_not_of("0123456789abcdef", 37) == string::npos, "bad reboot record");
        return {bytes.substr(0, 36), bytes.substr(37, 64), bytes.substr(101), bytes[36] == 'U'};
    }
    enum class Phase { WrongImage, Restart, Verify };
    Phase phase(View current, View image) const {
        if (hex(digest(image)) != partition_hash) return Phase::WrongImage;
        return session == current ? Phase::Restart : Phase::Verify;
    }
    bool matches_boot(bool replaced, View identity, View pin, View plan) const {
        return update == replaced && binding == bind(identity, pin, plan);
    }
};

inline void check_update_links() {
    for (auto link : {"/system-update", "/etc/system-update"})
        check(!fs::exists(fs::symlink_status(link)), "another system update is pending");
}

inline void expect_boot(bool update, View partition, View identity, View pin, View plan) {
    check_update_links();
    check(!fs::exists(fs::symlink_status(awaiting)), "pending loader boot");
    BootReceipt record{boot_id(), hex(digest(partition)), BootReceipt::bind(identity, pin, plan), update};
    republish(awaiting, record.encode());
}
} // namespace k0
