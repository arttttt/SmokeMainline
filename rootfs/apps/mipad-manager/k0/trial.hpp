// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "format.hpp"
#include <stdexcept>

namespace k0 {
using std::string;

inline void check(bool ok, const char *why) {
    if (!ok) throw std::runtime_error(why);
}

inline string digest(View data) {
    string result(32, '\0');
    check(EVP_Digest(data.data(), data.size(), reinterpret_cast<unsigned char *>(result.data()),
                     nullptr, EVP_sha256(), nullptr) == 1, "SHA-256");
    return result;
}

inline string hex(View data) {
    constexpr char digits[] = "0123456789abcdef";
    string out;
    for (unsigned char c : data) {
        out += digits[c >> 4];
        out += digits[c & 15];
    }
    return out;
}

inline uint64_t generation(View plan) {
    return le32(plan.substr(8, 4)) | uint64_t(le32(plan.substr(12, 4))) << 32;
}

inline string identifier(View bytes, View prefix = {}) {
    auto name = bytes.substr(0, bytes.find('\0'));
    constexpr View chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-";
    check(field(bytes, name) && name.size() > prefix.size() &&
          name.substr(0, prefix.size()) == prefix &&
          chars.find(name[prefix.size()]) < chars.size() - 3 &&
          name.find_first_not_of(chars, prefix.size()) == View::npos, "k0 identifier");
    return string(name.substr(prefix.size()));
}

struct Slot {
    string folder, release, archive, hash;
    explicit Slot(View slot)
        : folder(identifier(slot.substr(0, 64), "/kernels/")),
          release(identifier(slot.substr(64, 64))),
          archive(slot.substr(128, 32)), hash(slot.substr(160, 32)) {
        check(!zero(archive) && !zero(hash), "empty k0 slot");
    }
};

inline bool validate_plan(View plan, View key) {
    check(plan.size() == 576 && signed_record(plan, key) &&
          plan.substr(0, 8) == View("K0PLAN\1\0", 8) && generation(plan) &&
          field(plan.substr(24, 32), "mocha") && field(plan.substr(56, 32), "smokemainline-armhf-v1") &&
          field(plan.substr(88, 40), "APP"), "k0 plan");
    Slot first(plan.substr(128, 192));
    if (zero(plan.substr(16, 8)) && zero(plan.substr(320, 192))) return false;
    Slot second(plan.substr(320, 192));
    check(plan.substr(16, 8) == View("\2\1\0\0\0\0\0\0", 8) &&
          first.folder != second.folder && first.release != second.release &&
          first.hash != second.hash && first.archive != second.archive, "k0 trial slots");
    return true;
}

inline unsigned validate_kit(View kit, const Slot &slot, View key, bool dev) {
    auto args = dev ? "rdinit=/init fbcon=font:TER16x32 console=tty0 console=ttyS0,115200n8 consoleblank=0 panic=10"
                    : "rdinit=/init fbcon=font:TER16x32 consoleblank=0 panic=10 console=tty0 quiet";
    check(kit.size() == 512 && matches(kit, slot.hash) && signed_record(kit, key) &&
          kit.substr(0, 8) == View("K0KIT\0\1\0", 8) && zero(kit.substr(12, 8)) &&
          field(kit.substr(20, 32), "mocha") && field(kit.substr(52, 32), "smokemainline-armhf-v1") &&
          field(kit.substr(84, 64), slot.release) && field(kit.substr(148, 128), args) &&
          kit.substr(276, 32) == slot.archive && !zero(kit.substr(308, 32)), "k0 kit");
    auto seq = le32(kit.substr(8, 4));
    check(seq && seq <= 0x7fffffff && (!dev || seq == 1), "k0 sequence");
    return seq;
}

inline uint32_t crc32(View bytes) {
    uint32_t crc = 0xffffffff;
    for (unsigned char c : bytes) {
        crc ^= c;
        for (int i = 0; i < 8; ++i) crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0u);
    }
    return ~crc;
}

// K0TRY v2. Construct the complete sector so that reserved bytes and CRC
// are checked along with the generation, plan, archive and kit digests.
inline string sector(View plan, unsigned phase) {
    check(plan.size() == 576 && plan[16] == 2 && phase <= 2, "k0 phase");
    string out("K0TRY\2\0\0", 8);
    out.append(plan.substr(8, 8));
    out += '\1';
    out += char(phase > 0);
    out += char(phase == 2);
    out.resize(24);
    out += digest(plan);
    out.append(plan.substr(448, 64));
    out += char(phase);
    out.resize(508);
    uint32_t crc = crc32(out);
    for (int i = 0; i < 4; ++i) out += char(crc >> (8 * i));
    return out;
}

// K0BR uses big endian even though both signed and durable records are LE.
// Version 2 adds the requested location. Only k0 2026.12.21 writes version 1.
// Keep reading it so that Manager can replace that loader.
constexpr size_t report_size = 176, old_report_size = 128;
inline bool known_report(View result) {
    if (result.size() == old_report_size)
        return result.substr(0, 5) == View("K0BR\1", 5) && zero(result.substr(120));
    return result.size() == report_size && result.substr(0, 5) == View("K0BR\2", 5) &&
           zero(result.substr(120, 8)) && result.substr(128, 5) == View("\1\3APP", 5) &&
           zero(result.substr(133));
}

inline void boot_result(View result, View plan, View release, bool trial, bool pending, bool dev,
                        bool exhausted = false) {
    auto slot = plan.substr(trial ? 320 : 128, 192);
    auto requested = exhausted ? plan.substr(480, 32) : slot.substr(160);
    string gen(plan.substr(8, 8));
    std::reverse(gen.begin(), gen.end());
    check(known_report(result) && result[5] == 1 &&
          result[6] == (trial ? 2 : 1) && result[7] == (exhausted ? 7 : 0) &&
          result.substr(8, 8) == gen &&
          result.substr(16, 32) == slot.substr(160) && matches(plan, result.substr(48, 32)) &&
          result[80] == pending && result[81] == plan[17] && result[82] == dev &&
          result[83] == (exhausted ? 2 : result[6]) && result.substr(84, 4) ==
              (pending ? View("\0\0\x75\x30", 4) : View("\0\0\0\0", 4)) &&
          result.substr(88, 32) == requested &&
          field(slot.substr(64, 64), release), "stale or unexpected k0 boot result");
}
} // namespace k0
