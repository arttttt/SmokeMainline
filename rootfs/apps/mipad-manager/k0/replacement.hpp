// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "loader.hpp"

namespace k0 {
// A release-signed transition between exact Android boot images. The
// signature binds both prefix boundaries, including for manual dev installs.
struct Replacement {
    string from, to, key, fallback, source, target, image_id, loader;
    unsigned previous, old_word, word;
    bool dev;

    static bool accepts(View bytes) { return bytes.substr(0, 8) == View("K0SWAP\2\0", 8); }

    Replacement(View bytes, View trusted) {
        check(accepts(bytes) && bytes.size() >= 252 + 32 + 64 && bytes.size() <= install_limit &&
              signed_record(bytes, trusted), "untrusted loader update");
        from = identifier(bytes.substr(8, 32));
        to = identifier(bytes.substr(40, 32));
        unsigned profile = le32(bytes.substr(72, 4));
        dev = profile == 1;
        previous = le32(bytes.substr(76, 4));
        old_word = le32(bytes.substr(80, 4));
        unsigned length = le32(bytes.substr(84, 4));
        word = le32(bytes.substr(88, 4));
        key = bytes.substr(92, 32);
        fallback = bytes.substr(124, 32);
        source = bytes.substr(156, 32);
        target = bytes.substr(188, 32);
        image_id = bytes.substr(220, 32);
        auto valid = [](unsigned size, unsigned off) {
            return size >= 32 && size <= install_limit && !(size % 8) && !(off % 4) && off <= size - 4;
        };
        check(profile <= 1 && valid(previous, old_word) && valid(length, word) &&
              bytes.size() == 252 + length + 64 && from != to && source != target &&
              !zero(key) && !zero(fallback), "loader update bounds");
        loader = bytes.substr(252, length);
        check(loader.find(key) != string::npos && loader.find(key) == loader.rfind(key),
              "unexpected loader key");
    }

    string replace(View lnx, View expected_key, bool development) const {
        auto size = original_size(lnx);
        check(key == expected_key && dev == development && size <= lnx.size() &&
              matches(lnx.substr(0, size), source), "wrong installed loader");
        auto payload = le32(lnx.substr(8, 4));
        check(lnx.substr(0, 8) == "ANDROID!" && le32(lnx.substr(36, 4)) == 2048 &&
              !le32(lnx.substr(24, 4)) && payload >= previous + 48 &&
              le32(lnx.substr(2048 + old_word, 4)) == payload, "wrong loader boundary");
        auto old = lnx.substr(2048, previous);
        auto kernel = lnx.substr(2048 + previous, payload - previous);
        check(old.find(key) != View::npos && old.find(key) == old.rfind(key) &&
              le32(kernel.substr(36, 4)) == 0x016f2818 &&
              le32(kernel.substr(44, 4)) >= le32(kernel.substr(40, 4)) &&
              le32(kernel.substr(44, 4)) - le32(kernel.substr(40, 4)) == kernel.size(),
              "invalid embedded kernel");
        check(le32(View(loader).substr(word, 4)) == loader.size() + kernel.size(), "wrong new boundary");
        string result(lnx.substr(0, 2048));
        result.replace(8, 4, loader, word, 4);
        result.replace(576, 32, image_id);
        result += loader;
        result += kernel;
        result.resize(aligned(result.size()));
        auto tail = 2048 + aligned(payload), ramdisk = aligned(le32(lnx.substr(16, 4)));
        result += lnx.substr(tail, ramdisk);
        auto tree = report_tree(lnx.substr(tail + ramdisk, le32(lnx.substr(40, 4))));
        result.replace(40, 4, little(tree.size()));
        result += tree;
        result.resize(aligned(result.size()));
        check(result.size() <= lnx.size() && original_size(result) == result.size() &&
              matches(result, target), "wrong replacement image");
        return result;
    }
};
// The files of an installation follow the same loader record.
inline bool is_update(View bytes) {
    return Replacement::accepts(bytes) || (Loader::accepts(bytes) && Loader::length(bytes) == bytes.size());
}

// Only write the image prefix. Include untouched bytes in the readback check.
inline string replaced_partition(View old, View image) {
    check(image.size() <= old.size(), "short LNX");
    string result(image);
    result += old.substr(image.size());
    return result;
}

inline string recorded_version(const Replacement &update, View previous, View actual,
                               View key, bool dev) {
    auto image = update.replace(previous, key, dev);
    if (actual == previous) return update.from;
    if (actual == replaced_partition(previous, image)) return update.to;
    return {};
}

// Match the live image against independent signed evidence. A full-device
// digest distinguishes a completed write from a torn write, but never
// authorizes a loader by itself.
inline string identify_loader(View proof, View trusted, View current, View key, bool dev,
                              const First *first, string &fallback, string &emergency) {
    auto size = original_size(current);
    check(size <= current.size(), "truncated loader");
    auto image = current.substr(0, size);
    if (Loader::accepts(proof)) {
        Loader record(proof, trusted);
        check(!dev && first && record.key == key && record.compose(*first, current) == image,
              "unverified public loader");
        fallback = first->source;
        return record.version;
    }
    Replacement record(proof, trusted);
    check(record.dev == dev && record.key == key, "wrong loader profile");
    bool target = matches(image, record.target);
    check(target || matches(image, record.source), "unverified loader transition");
    auto prefix = target ? record.loader.size() : record.previous;
    auto length = le32(image.substr(8, 4));
    check(length > prefix, "embedded kernel size");
    emergency = digest(image.substr(2048 + prefix, length - prefix));
    fallback = record.fallback;
    return target ? record.to : record.from;
}
} // namespace k0
