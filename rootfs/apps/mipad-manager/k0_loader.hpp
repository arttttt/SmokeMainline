// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_first.hpp"

namespace k0 {
inline string little(unsigned n) {
    string bytes(4, 0);
    for (unsigned i = 0; i < 4; ++i) bytes[i] = char(n >> (8 * i));
    return bytes;
}

// Authenticate the fallback directly from LNX. The signed initial header,
// prefix, DTB and target digest also cover padding. Only the size of the
// boot report may differ from the original outer DTB.
inline View fallback_kernel(const First &first, View image) {
    auto size = original_size(image);
    auto payload = le32(image.substr(8, 4));
    auto kernel_size = le32(View(first.kit).substr(340, 4));
    check(size <= image.size() && payload > kernel_size && kernel_size >= 48, "fallback bounds");
    auto kernel = image.substr(2048 + payload - kernel_size, kernel_size);
    string original = first.header + first.loader;
    original += kernel;
    original.resize(aligned(original.size()));
    auto ramdisk = 2048 + aligned(payload), length = aligned(le32(image.substr(16, 4)));
    auto tree = image.substr(ramdisk + length, le32(image.substr(40, 4)));
    check((tree == first.dtb || tree == report_tree(first.dtb)) &&
          zero(image.substr(ramdisk + length + tree.size(), size - ramdisk - length - tree.size())),
          "changed loader DTB");
    original += image.substr(ramdisk, length);
    original += first.dtb;
    original.resize(aligned(original.size()));
    check(matches(original, first.target) && matches(kernel, View(first.kit).substr(344, 32)),
          "changed emergency kernel, ramdisk or DTB");
    return kernel;
}

// A public loader authorizes one template, irrespective of the previous
// version. Its only variable word is the size of the combined payload.
struct Loader {
    string version, key, code;
    unsigned word, maximum;
    bool logo;
    static bool accepts(View bytes) { return bytes.substr(0, 8) == View("K0LOAD\2\0", 8); }
    Loader(View bytes, View trusted) {
        check(accepts(bytes) && bytes.size() >= 88 + 32 + 64 && bytes.size() <= install_limit &&
              signed_record(bytes, trusted), "untrusted loader");
        version = identifier(bytes.substr(8, 32));
        key = bytes.substr(40, 32);
        word = le32(bytes.substr(72, 4));
        auto length = le32(bytes.substr(76, 4));
        maximum = le32(bytes.substr(80, 4));
        auto display = le32(bytes.substr(84, 4));
        logo = display == 1;
        code = bytes.substr(88, bytes.size() - 88 - 64);
        check(length == code.size() && !(length % 8) && !(word % 4) && word <= length - 4 &&
              le32(View(code).substr(word, 4)) == length && display <= 1 &&
              maximum > length && maximum <= (22u << 20) - (128u << 10) &&
              !zero(key) && code.find(key) != string::npos && code.find(key) == code.rfind(key),
              "invalid loader template");
    }

    string compose(const First &first, View current) const {
        check(first.key == key, "wrong APP key");
        auto kernel = fallback_kernel(first, current);
        check(code.size() + kernel.size() <= maximum, "loader payload limit");
        auto dtb = report_tree(first.dtb);
        auto chosen = fdt_path_offset(dtb.data(), "/chosen");
        check(chosen >= 0 && (logo || !fdt_getprop(dtb.data(), chosen, "k0,display", nullptr)),
              "loader display support");
        string payload = code;
        payload.replace(word, 4, little(code.size() + kernel.size()));
        check(payload.find(key) == code.find(key) && payload.rfind(key) == code.find(key),
              "APP key overlaps size word");
        payload += kernel;
        string result = first.header;
        result.replace(8, 4, little(payload.size()));
        result.replace(40, 4, little(dtb.size()));
        auto ramdisk = current.substr(2048 + aligned(le32(current.substr(8, 4))),
                                      le32(View(first.header).substr(16, 4)));
        // Android v0 image ID, including the zero-length second stage.
        std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> id(EVP_MD_CTX_new(), EVP_MD_CTX_free);
        check(id && EVP_DigestInit_ex(id.get(), EVP_sha1(), nullptr) == 1, "image ID");
        for (auto part : {View(payload), ramdisk, View(""), View(dtb)}) {
            check(EVP_DigestUpdate(id.get(), part.data(), part.size()) == 1 &&
                  EVP_DigestUpdate(id.get(), little(part.size()).data(), 4) == 1, "image ID");
            result += part;
            result.resize(aligned(result.size()));
        }
        result.replace(576, 32, 32, '\0');
        check(EVP_DigestFinal_ex(id.get(), reinterpret_cast<unsigned char *>(result.data() + 576),
                                 nullptr) == 1 && result.size() <= current.size() &&
              original_size(result) == result.size(), "invalid loader image");
        return result;
    }
};
} // namespace k0
