// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "boot.hpp"
#include <algorithm>
#include <memory>
#include <utility>
#include <openssl/evp.h>
#include <string_view>

// Check whether a standalone LNX can supply the files of the first working
// kit. This does not authorize an install or accept a key from the kit.
namespace k0 {
using View = std::string_view;

inline bool zero(View bytes) {
    return bytes.find_first_not_of('\0') == View::npos;
}

inline bool field(View bytes, View expected) {
    return !expected.empty() && expected.size() < bytes.size() &&
           bytes.substr(0, expected.size()) == expected && zero(bytes.substr(expected.size()));
}

inline uint32_t le32(View bytes) {
    auto p = reinterpret_cast<const unsigned char *>(bytes.data());
    return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
}

inline bool signed_record(View record, View trusted_key) {
    if (trusted_key.size() != 32 || record.size() <= 64) return false;
    auto bytes = [](View s) { return reinterpret_cast<const unsigned char *>(s.data()); };
    std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)> key(
        EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519, nullptr, bytes(trusted_key), 32), EVP_PKEY_free);
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    auto body = record.substr(0, record.size() - 64);
    return key && ctx && EVP_DigestVerifyInit(ctx.get(), nullptr, nullptr, nullptr, key.get()) == 1 &&
           EVP_DigestVerify(ctx.get(), bytes(record.substr(body.size())), 64,
                            bytes(body), body.size()) == 1;
}

inline bool matches(View data, View digest) {
    unsigned char hash[32];
    return digest.size() == sizeof hash &&
           EVP_Digest(data.data(), data.size(), hash, nullptr, EVP_sha256(), nullptr) == 1 &&
           std::memcmp(hash, digest.data(), sizeof hash) == 0;
}

struct InitialKit {
    std::string directory;
    std::array<std::string, 3> sections;
};

// The caller supplies the independently established kernel release and the
// trusted APP key. A missing plan on APP is normal here. Both records come
// from the installation package and must name a single working kernel.
inline bool initial_kit(std::istream &lnx, View release, View boot_sha256, View key,
                        View plan, View kit, InitialKit &out) {
    if (plan.size() != 576 || kit.size() != 512 ||
        !signed_record(plan, key) || !signed_record(kit, key) ||
        plan.substr(0, 8) != View("K0PLAN\1\0", 8) || zero(plan.substr(8, 8)) ||
        !zero(plan.substr(16, 8)) || !field(plan.substr(24, 32), "mocha") ||
        !field(plan.substr(56, 32), "smokemainline-armhf-v1") ||
        !field(plan.substr(88, 40), "APP") || !zero(plan.substr(320, 192)) ||
        !field(plan.substr(192, 64), release) || zero(plan.substr(256, 32)) ||
        !matches(kit, plan.substr(288, 32))) return false;

    const auto path = plan.substr(128, 64);
    const auto dir = path.substr(0, path.find('\0'));
    auto identifier = [](View value) {
        constexpr View allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-";
        return !value.empty() && allowed.find(value.front()) < allowed.size() - 3 &&
               value.find_first_not_of(allowed) == View::npos;
    };
    if (!field(path, dir) || dir.substr(0, 9) != "/kernels/" || !identifier(dir.substr(9)) ||
        !identifier(release) || kit.substr(0, 8) != View("K0KIT\0\1\0", 8) ||
        !le32(kit.substr(8, 4)) || le32(kit.substr(8, 4)) > 0x7fffffff ||
        !zero(kit.substr(12, 8)) || kit.substr(20, 64) != plan.substr(24, 64) ||
        !field(kit.substr(84, 64), release) || kit.substr(276, 32) != plan.substr(256, 32) ||
        zero(kit.substr(308, 32)) || !standalone_boot(lnx)) return false;

    std::string header(2048, '\0');
    if (!lnx.seekg(0) || !lnx.read(header.data(), header.size())) return false;
    auto cmd = View(header).substr(64, 512);
    auto args = cmd.substr(0, cmd.find('\0'));
    if (!field(cmd, args) || !field(kit.substr(148, 128), args) ||
        (args != "rdinit=/init fbcon=font:TER16x32 consoleblank=0 panic=10 console=tty0 quiet" &&
         args != "rdinit=/init fbcon=font:TER16x32 console=tty0 console=ttyS0,115200n8 consoleblank=0 panic=10"))
        return false;

    // Android v0 includes an empty second stage between the ramdisk and DTB.
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> id(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    if (!id || EVP_DigestInit_ex(id.get(), EVP_sha1(), nullptr) != 1) return false;
    InitialKit candidate;
    candidate.directory = dir;
    size_t offset = header.size();
    constexpr size_t sizes[] = {8, 16, 40};
    for (size_t i = 0; i < candidate.sections.size(); ++i) {
        auto descriptor = kit.substr(340 + 36 * i, 36);
        auto size = le32(descriptor);
        if (!size || size > 20 * 1024 * 1024 - offset ||
            size != le32(View(header).substr(sizes[i], 4))) return false;
        auto &data = candidate.sections[i];
        data.resize(size);
        if (!lnx.seekg(offset) || !lnx.read(data.data(), size) ||
            !matches(data, descriptor.substr(4))) return false;
        if (EVP_DigestUpdate(id.get(), data.data(), size) != 1 ||
            EVP_DigestUpdate(id.get(), descriptor.data(), 4) != 1 ||
            (i == 1 && EVP_DigestUpdate(id.get(), header.data() + 24, 4) != 1)) return false;
        offset += (size + 2047) & ~2047u;
    }
    unsigned char hash[20];
    if (EVP_DigestFinal_ex(id.get(), hash, nullptr) != 1 ||
        std::memcmp(hash, header.data() + 576, sizeof hash)) return false;
    // Compare the entire original Android container, including the header
    // and page padding. A copy of LNX may also contain an unused tail.
    if (boot_sha256.size() != 64 || !lnx.seekg(0) ||
        EVP_DigestInit_ex(id.get(), EVP_sha256(), nullptr) != 1) return false;
    std::array<char, 16384> chunk;
    while (offset) {
        size_t n = std::min(offset, chunk.size());
        if (!lnx.read(chunk.data(), n) || EVP_DigestUpdate(id.get(), chunk.data(), n) != 1) return false;
        offset -= n;
    }
    unsigned char full[32];
    if (EVP_DigestFinal_ex(id.get(), full, nullptr) != 1) return false;
    constexpr char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof full; ++i)
        if (boot_sha256[i * 2] != hex[full[i] >> 4] || boot_sha256[i * 2 + 1] != hex[full[i] & 15])
            return false;
    out = std::move(candidate);
    return true;
}
} // namespace k0
