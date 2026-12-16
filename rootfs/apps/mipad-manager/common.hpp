// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "power.hpp"
#include <gio/gio.h>
#include <libintl.h>
#include <clocale>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <array>
#include <cstdlib>
#include <unistd.h>

namespace fs = std::filesystem;
using std::string;
#define _(s) gettext(s)
constexpr const char *app_id = "com.github.arttttt.MiPadManager";
constexpr const char *helper = "/usr/libexec/mipad-update";
constexpr std::array<const char *, 3> components{"kernel", "mesa", "manager"};

inline void language() {
    setlocale(LC_ALL, "");
    // Both translations use message IDs. The C locale disables gettext.
    const auto *languages = g_get_language_names();
    bool russian = false;
    for (auto p = languages; *p; ++p) {
        if (g_str_has_prefix(*p, "ru")) { russian = true; break; }
        if (g_str_has_prefix(*p, "en")) break;
    }
    g_setenv("LANGUAGE", russian ? "ru:en" : "en", true);
    auto messages = setlocale(LC_MESSAGES, nullptr);
    if (!messages || messages[0] == 'C' || g_str_equal(messages, "POSIX")) {
        g_setenv("LC_MESSAGES", "en_US.UTF-8", true);
        setlocale(LC_MESSAGES, "en_US.UTF-8");
    }
    bindtextdomain("mipad-manager", "/usr/share/locale");
    bind_textdomain_codeset("mipad-manager", "UTF-8");
    textdomain("mipad-manager");
}
inline string label(const string &id) {
    return id == "kernel" ? _("component.kernel") : id == "mesa" ? _("component.mesa") : _("app.name");
}
inline string line(const fs::path &path) {
    std::ifstream in(path);
    string text;
    std::getline(in, text);
    return text.c_str(); // Device tree strings have a trailing NUL.
}
inline fs::path cache() {
    auto dir = fs::path(g_get_user_cache_dir()) / "mipad-manager";
    g_mkdir_with_parents(dir.c_str(), 0700);
    return dir;
}
struct Status {
    string state = "unknown", version;
    long sequence = 0;
    bool available() const { return state == "available"; }
};
inline Status status(const string &id) {
    std::istringstream in(line(cache() / (id + ".status")));
    Status s;
    if (!(in >> s.state >> s.sequence >> s.version)) return {};
    return s;
}
inline bool save(const fs::path &file, const string &data) {
    return g_file_set_contents(file.c_str(), data.data(), data.size(), nullptr);
}

inline UpdateIssue readiness(const Battery &battery) {
    auto issue = battery.readiness();
    if (issue != UpdateIssue::none) return issue;
    std::error_code ec;
    auto space = fs::space("/", ec);
    if (ec || space.available < 512 * 1024 * 1024) return UpdateIssue::space;
    for (auto path : {"/system-update", "/etc/system-update"}) {
        auto type = fs::symlink_status(path, ec).type();
        if (type != fs::file_type::not_found) return UpdateIssue::pending;
    }
    return UpdateIssue::none;
}
