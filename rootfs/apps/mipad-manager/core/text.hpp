// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <glib.h>
#include <algorithm>
#include <iterator>
#include <string_view>

// Mark an ID that is translated where it is shown.
#define N_(id) id
#define _(s) message_text(s)

constexpr const char *absent = "-";

// GLib reads the session preferences even on a minimal C-only rootfs.
inline bool use_russian() {
    for (auto p = g_get_language_names(); *p; ++p) {
        std::string_view locale(*p);
        auto code = locale.substr(0, locale.find_first_of("_-.@"));
        if (code == "ru") return true;
        if (code == "en" || code == "C" || code == "POSIX") break;
    }
    return false;
}

inline const char *message_text(std::string_view id) {
    struct Message { std::string_view key; const char *en, *ru; };
    static constexpr Message catalog[] = {
#include "messages.inc"
    };
    auto end = std::end(catalog);
    auto item = std::lower_bound(std::begin(catalog), end, id,
        [](const Message &entry, std::string_view key) { return entry.key < key; });
    if (item == end || item->key != id) return absent;
    return use_russian() ? item->ru : item->en;
}
