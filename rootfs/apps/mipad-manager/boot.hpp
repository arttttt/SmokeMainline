// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <array>
#include <cstdint>
#include <cstring>
#include <istream>
#include <string>

// This is a layout guard for the legacy writer. The downloaded image is
// authenticated independently. Unknown on-disk layouts must stay untouched.
inline bool standalone_boot(std::istream &input) {
    constexpr uint32_t page = 2048;
    constexpr uint32_t limit = 20 * 1024 * 1024;
    std::array<unsigned char, page> header{};
    if (!input.read(reinterpret_cast<char *>(header.data()), page) ||
        std::memcmp(header.data(), "ANDROID!", 8)) return false;
    auto word = [&](size_t i) {
        return uint32_t(header[i]) | (uint32_t(header[i + 1]) << 8) |
               (uint32_t(header[i + 2]) << 16) | (uint32_t(header[i + 3]) << 24);
    };
    auto kernel = word(8), ramdisk = word(16), dt = word(40);
    if (word(12) != 0x10008000 || word(20) != 0x12000000 || word(24) ||
        word(32) != 0x10000100 || word(36) != page || kernel < 48 ||
        kernel > limit || !ramdisk || ramdisk > limit || dt < 40 || dt > 2 * 1024 * 1024)
        return false;
    auto align = [](uint32_t size) { return (size + page - 1) & ~(page - 1); };
    auto offset = page + align(kernel) + align(ramdisk);
    if (offset + align(dt) > limit ||
        !input.read(reinterpret_cast<char *>(header.data()), 48) ||
        word(36) != 0x016f2818 || word(44) < word(40) || word(44) - word(40) != kernel)
        return false;

    std::string tree(dt, '\0');
    if (!input.seekg(offset) || !input.read(tree.data(), dt)) return false;
    auto bytes = reinterpret_cast<const unsigned char *>(tree.data());
    auto size = (uint32_t(bytes[4]) << 24) | (uint32_t(bytes[5]) << 16) |
                (uint32_t(bytes[6]) << 8) | bytes[7];
    return std::memcmp(bytes, "\xd0\x0d\xfe\xed", 4) == 0 && size == dt &&
           tree.find(std::string("xiaomi,mocha\0", 13)) != std::string::npos &&
           tree.find("k0,") == std::string::npos;
}
