// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "loader_status.hpp"
#include "packages.hpp"
#include <gio/gio.h>

inline bool working_kernel(const string &id) {
    return id == "kernel" && fs::exists(paths::k0_config / "working-only");
}

// Only a verified public boot may accept a permanent working release.
// Check the live policy even when showing cached results.
inline const char *kernel_restriction(const string &id,
                                      const fs::path &dir = paths::k0_config,
                                      const fs::path &ready = paths::k0_working) {
    if (id != "kernel" || !fs::exists(dir)) return nullptr;
    auto profile = line(dir / "profile");
    if (profile == "dev") return "development";
    if (profile != "public" || (fs::exists(dir / "working-only") && !fs::exists(ready)))
        return "restricted";
    return nullptr;
}

// A package that dpkg could not finish counts as absent, so that it can be
// installed again.
inline string packaged(const string &id) {
    auto &all = package_states();
    auto found = all.find(component(id).package);
    if (found == all.end()) return {};
    return found->second.state == "installed" ? found->second.version : absent;
}

inline string installed(const string &id) {
    if (id == "k0") {
        LoaderStatus boot;
        if (boot.initial() || boot.restorable()) return absent;
        return boot.version == "-" ? string() : boot.version;
    }
    // The package may be newer than LNX after an interrupted installation.
    if (id == "kernel") return line("/proc/sys/kernel/osrelease");
    auto version = packaged(id);
    if (version.empty() && id == "system" && package_states().count(component("kernel").package)) return absent;
    return version;
}

// The first installer and earlier managers did not record the release date.
inline string historical_date(const string &id, const string &version,
                              const char *path = "/usr/share/mipad-manager/history/versions.ini") {
    g_autoptr(GKeyFile) key = g_key_file_new();
    if (!g_key_file_load_from_file(key, path, G_KEY_FILE_NONE, nullptr)) return {};
    g_autofree char *date = g_key_file_get_string(key, id.c_str(), version.c_str(), nullptr);
    return date ? date : "";
}

// Keep package identities intact for comparisons, signatures and module paths.
inline string display_version(const string &id, const string &version, string date = {}) {
    if (version.empty() || component(id).dated) return version;
    auto base = version.substr(0, version.find(id == "kernel" ? "-smoke-" : "-0smoke"));
    if (date.empty()) date = historical_date(id, version);
    return date.empty() ? base : base + "-" + date;
}

struct Status {
    string state = "unknown", local, version, changes, local_date, date, actions;
    long sequence = 0;
    bool available() const { return state == "available"; }
    string display(const string &id, const string &package_version) const {
        if (package_version == version && !date.empty())
            return display_version(id, package_version, date);
        return display_version(id, package_version, package_version == local ? local_date : "");
    }
    string target(const string &id) const {
        auto text = display(id, version);
        if (available() && text == display(id, local))
            text += string(" · ") + _("status.new_build");
        return text;
    }
};

inline Status read_status(const fs::path &path, const string &local, const char *restriction = nullptr,
                          const string &working = {}, const string &binding = {}) {
    Status s;
    s.local = local;
    if (restriction) s.state = restriction;
    g_autoptr(GKeyFile) key = g_key_file_new();
    if (s.local.empty() || !g_key_file_load_from_file(key, path.c_str(), G_KEY_FILE_NONE, nullptr))
        return s;
    auto get = [&](const char *name) {
        g_autofree char *text = g_key_file_get_string(key, "release", name, nullptr);
        return string(text ? text : "");
    };
    // An offline install changes dpkg before the next check. Carry over only
    // the date of the exact package, never the old offer or its notes.
    auto candidate = get("version");
    auto date = get("date");
    if (candidate == local) s.local_date = date;
    if (get("installed") != s.local || get("working") != working || get("binding") != binding) return s;
    if (s.local_date.empty()) s.local_date = get("installed_date");
    if (restriction) return s;
    auto state = get("state");
    // Removing a restriction requires a new check, even on the same kernel.
    if (state == "development" || state == "restricted") return s;
    s.state = state;
    s.version = candidate;
    s.date = date;
    s.sequence = g_key_file_get_int64(key, "release", "sequence", nullptr);
    if (s.available() && (s.sequence <= 0 || s.version.empty() || s.version == s.local ||
                          (!working.empty() && s.sequence <= g_ascii_strtoll(working.c_str(), nullptr, 10))))
        s.state = "unknown";
    if (s.available()) s.actions = get("actions");
    if (s.available() || s.version == s.local) {
        s.changes = get(use_russian() ? "ru" : "en");
        if (s.changes.empty()) s.changes = get("en");
    }
    return s;
}

inline Status status(const string &id) {
    if (id == "k0") {
        LoaderStatus boot;
        if (!boot.eligible()) {
            Status result;
            result.local = installed(id);
            result.state = boot.state == "development" ? "development" : "local";
            return result;
        }
        return read_status(cache() / "k0.status", installed(id), nullptr, {}, loader_binding());
    }
    return read_status(cache() / (id + ".status"), installed(id), kernel_restriction(id),
                       working_kernel(id) ? line(paths::k0_working) : "");
}

template<void (*callback)()> inline GFileMonitor *watch_checks() {
    g_autoptr(GFile) dir = g_file_new_for_path(cache().c_str());
    auto monitor = g_file_monitor_directory(dir, G_FILE_MONITOR_NONE, nullptr, nullptr);
    if (monitor) {
        g_signal_connect(monitor, "changed", G_CALLBACK(+[](GFileMonitor *, GFile *f, GFile *,
                                                          GFileMonitorEvent, gpointer) {
            g_autofree char *name = g_file_get_basename(f);
            if (g_str_equal(name, "checked")) callback();
        }), nullptr);
    }
    return monitor;
}

