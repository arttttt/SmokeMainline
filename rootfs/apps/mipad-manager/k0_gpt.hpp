// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_trial.hpp"
#include <map>
#include <vector>

namespace k0 {
using Bounds = std::pair<uint32_t, uint32_t>; // First sector and sector count.
using Partitions = std::map<string, Bounds>;

inline uint32_t lba(View bytes, unsigned off) {
    check(le32(bytes.substr(off + 4, 4)) == 0, "GPT exceeds loader addressing");
    return le32(bytes.substr(off, 4));
}

inline uint32_t gpt_header(View bytes, uint32_t here, uint32_t other) {
    string header(bytes.substr(0, 92));
    auto checksum = le32(bytes.substr(16, 4));
    header.replace(16, 4, 4, '\0');
    check(bytes.substr(0, 8) == "EFI PART" && le32(bytes.substr(8, 4)) == 0x10000 &&
          le32(bytes.substr(12, 4)) == 92 && zero(bytes.substr(20, 4)) &&
          crc32(header) == checksum && lba(bytes, 24) == here && lba(bytes, 32) == other, "GPT header");
    return lba(bytes, 72);
}

// Both complete arrays must fit inside the regions covered by the layout
// fingerprint. A short array can sit immediately before the backup header.
inline void check_gpt(View head, View tail, uint64_t sectors, const Partitions &expected) {
    check(head.size() == 34 * 512 && tail.size() == 33 * 512 &&
          sectors > 67 && sectors <= UINT32_MAX, "GPT size");
    auto primary = head.substr(512, 512), backup = tail.substr(32 * 512);
    auto table = gpt_header(primary, 1, sectors - 1);
    auto mirror = gpt_header(backup, sectors - 1, 1);
    auto count = le32(primary.substr(80, 4));
    auto first = lba(primary, 40), last = lba(primary, 48);
    check(first >= 34 && last >= first && last < sectors - 33 &&
          primary.substr(40, 32) == backup.substr(40, 32) &&
          primary.substr(80, 12) == backup.substr(80, 12) &&
          count && count <= 128 && le32(primary.substr(84, 4)) == 128, "GPT geometry");
    auto blocks = (count + 3) / 4;
    check(table >= 2 && table <= 34 - blocks &&
          mirror >= sectors - 33 && mirror <= sectors - 1 - blocks, "GPT table location");
    auto entries = head.substr(table * 512, count * 128);
    check(entries == tail.substr((mirror - (sectors - 33)) * 512, entries.size()) &&
          crc32(entries) == le32(primary.substr(88, 4)), "GPT tables");
    Partitions found;
    std::vector<Bounds> used;
    for (unsigned i = 0; i < count; ++i) {
        auto entry = entries.substr(i * 128, 128);
        if (zero(entry.substr(0, 16))) continue;
        auto start = lba(entry, 32), end = lba(entry, 40);
        check(start >= first && start <= end && end <= last, "GPT partition");
        for (auto [x, y] : used) check(end < x || start > y, "overlapping GPT partitions");
        used.emplace_back(start, end);
        string name;
        for (size_t j = 56; j < 128 && (entry[j] || entry[j + 1]); j += 2)
            name += entry[j + 1] ? '?' : entry[j];
        if (expected.count(name))
            check(found.emplace(name, Bounds{start, end - start + 1}).second, "duplicate GPT name");
    }
    check(found == expected, "partition map disagrees with Linux");
}
} // namespace k0
