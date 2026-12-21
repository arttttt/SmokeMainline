// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_gpt.hpp"

namespace k0 {
constexpr uint64_t app_reserve = 1 << 20;
constexpr uint64_t app_free = 21 << 20;

// The boot area is fixed. System size, optional AP1, cache and the final
// alignment gap vary. Never derive APP length by subtracting UDA and APP.
inline bool mocha_layout(const Partitions &bounds, uint64_t sectors) {
    auto [start, count] = bounds.at("APP");
    auto [root, length] = bounds.at("UDA");
    constexpr uint32_t mib = 2048; // 512-byte sectors
    auto end = uint64_t(root) + length;
    return bounds.at("LNX") == Bounds{393216, 40960} &&
           start == 256 * mib && uint64_t(count) * 512 >= app_free + app_reserve && !(count % 8) &&
           uint64_t(start) + count < root && !(root % 8) && length &&
           end + 33 <= sectors && sectors - end <= 2 * mib;
}

inline bool usable_superblock(View sb, uint64_t bytes, bool allow_full = false) {
    if (sb.size() < 340 || bytes <= app_reserve || bytes % 4096) return false;
    auto word = [&](size_t i) { return le32(sb.substr(i, 4)); };
    auto half = [&](size_t i) { return word(i) & 65535; };
    auto blocks = word(4), flags = word(96), inode = half(88);
    auto groups = word(32), per = word(40);
    return word(56) == 0x0001ef53 && word(24) == 2 && !word(20) && !word(336) &&
           (blocks == (bytes - app_reserve) / 4096 || (allow_full && blocks == bytes / 4096)) &&
           !(word(92) & 4) && (flags & 0x42) == 0x42 && !(flags & ~0x22c2) &&
           !(word(100) & 0x200) && (!(flags & 128) || half(254) == 64) &&
           (inode == 128 || inode == 256 || inode == 512) && groups && per && word(0) >= 2 &&
           (word(0) - 1) / per <= (blocks - 1) / groups;
}

enum class Preparation { Ready, Repair, Erase, Recovery };
constexpr uint64_t attempt_offsets[] = {0, app_reserve / 2};

inline Preparation classify_app(View sb, View tail, uint64_t bytes) {
    check(sb.size() >= 340 && tail.size() == app_reserve, "short APP inspection");
    for (auto i : attempt_offsets)
        if (tail.substr(i, 5) == "K0TRY") return Preparation::Recovery;
    if (!zero(tail)) return Preparation::Erase;
    if (usable_superblock(sb, bytes)) return Preparation::Ready;
    string clean(sb);
    clean[58] = 1;
    clean[59] = 0;
    return usable_superblock(clean, bytes) ? Preparation::Repair : Preparation::Erase;
}

inline string approval(View operation, View identity, View state, View installer) {
    check(operation == "erase" || operation == "repair" || operation == "retry", "APP action");
    return string(operation) + "-" + hex(digest(digest(identity) + digest(state) + digest(installer)));
}
} // namespace k0
