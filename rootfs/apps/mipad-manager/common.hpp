// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "power.hpp"
#include <gio/gio.h>
#include <algorithm>
#include <string_view>
#include <clocale>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <array>
#include <map>
#include <cstdlib>
#include <cstdio>
#include <memory>
#include <unistd.h>

namespace fs = std::filesystem;
using std::string;
struct CloseFile {
    void operator()(FILE *file) const { fclose(file); }
};
using FileStream = std::unique_ptr<FILE, CloseFile>;
#define _(s) message_text(s)
constexpr const char *app_id = "com.github.arttttt.MiPadManager";
constexpr const char *helper = "/usr/libexec/mipad-update";
constexpr std::array<const char *, 5> components{"kernel", "mesa", "system", "manager", "k0"};
constexpr int component_count = components.size();
constexpr const char *system_package = "smokemainline-system";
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

inline string label(const string &id) {
    if (id == "k0") return _("loader.title");
    if (id == "system") return _("component.system");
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
inline bool save(const fs::path &file, const string &data) {
    return g_file_set_contents(file.c_str(), data.data(), data.size(), nullptr);
}
inline const char *package(const string &id) {
    if (id == "system") return system_package;
    return id == "kernel" ? "smokemainline-kernel" : id == "mesa" ? "mesa-libgallium" : "mipad-manager";
}

// The first Debian image has the kernel but no system inventory. Query
// smokemainline-* so missing optional packages do not break other channels.
struct PackageState {
    string version, source, state;
};
using PackageStates = std::map<string, PackageState>;
inline const PackageStates &package_states() {
    static PackageStates versions;
    static fs::file_time_type stamp{};
    std::error_code ec;
    auto now = fs::last_write_time("/var/lib/dpkg/status", ec);
    if (ec || stamp != now) {
        versions.clear();
        stamp = {};
        if (ec) return versions;
        const char *args[] = {"/usr/bin/dpkg-query", "-W",
                              "-f=${Package} ${db:Status-Status} ${Version} ${source:Package}\\n",
                              "smokemainline-*", package("mesa"), package("manager"), nullptr};
        g_autofree char *out = nullptr;
        int rc = -1;
        if (!g_spawn_sync(nullptr, const_cast<char **>(args), nullptr, G_SPAWN_DEFAULT, nullptr,
                          nullptr, &out, nullptr, &rc, nullptr) || rc != 0 || !out) return versions;
        std::istringstream input(out);
        string row;
        while (std::getline(input, row)) {
            std::istringstream fields(row);
            string name;
            PackageState item;
            if (fields >> name >> item.state >> item.version >> item.source)
                versions[name] = item;
        }
        stamp = now;
    }
    return versions;
}
inline bool working_kernel(const string &id) {
    return id == "kernel" && fs::exists("/etc/smokemainline/k0/working-only");
}

// Only a verified public boot may accept a permanent working release.
// Check the live policy even when showing cached results.
inline const char *kernel_restriction(const string &id,
                                      const fs::path &dir = "/etc/smokemainline/k0",
                                      const fs::path &ready = "/run/smoke/k0-working") {
    if (id != "kernel" || !fs::exists(dir)) return nullptr;
    auto profile = line(dir / "profile");
    if (profile == "dev") return "development";
    if (profile != "public" || (fs::exists(dir / "working-only") && !fs::exists(ready)))
        return "restricted";
    return nullptr;
}

struct LoaderStatus {
    string state, version, image, key, result;
    string reason; // Why the installation needs to be restored.
    int error = 1;
    explicit LoaderStatus(const string &report = line("/run/smoke/k0-status")) {
        std::istringstream input(report);
        input >> state;
        if (state == "plain") input >> image;
        else if (state == "restore") input >> reason >> version;
        else if (state == "error") input >> error >> image;
        else input >> version >> image >> key >> result >> error;
    }
    static bool fingerprint(const string &value) {
        return value.size() == 64 && value.find_first_not_of("0123456789abcdef") == string::npos;
    }
    bool restorable() const { return state == "restore"; }
    bool installed() const {
        return (state == "development" || state == "working") && fingerprint(image) && fingerprint(key);
    }
    bool initial() const {
        return (state == "plain" || state == "error") && fingerprint(image);
    }

    bool eligible() const {
        return initial() || restorable() ||
               (installed() && state == "working" && !version.empty() && version != "-");
    }
    string binding(const string &kernel) const {
        if (!eligible()) return {};
        return state + reason + "/" + image + "/" + version + "/" + key + "/" + kernel;
    }
    string asset() const { return initial() ? image : "loader"; }
    bool matches(const string &release, const string &app_key, const string &kernel) const {
        if (!eligible() || !fingerprint(app_key)) return false;
        if (restorable()) return true; // A complete installation replaces all parts.
        if (initial()) return !kernel.empty() && release == kernel;
        return release == "-" && key == app_key;
    }
};

inline string loader_binding() {
    return LoaderStatus().binding(line("/proc/sys/kernel/osrelease"));
}

inline string installed(const string &id) {
    if (id == "k0") {
        LoaderStatus boot;
        if (boot.initial() || boot.restorable()) return absent;
        return boot.version == "-" ? string() : boot.version;
    }
    if (id == "kernel" && fs::exists("/etc/smokemainline/k0"))
        return line("/proc/sys/kernel/osrelease");
    auto &all = package_states();
    auto found = all.find(package(id));
    if (found != all.end() && found->second.state == "installed") return found->second.version;
    if (id == "system" && all.count(package("kernel"))) return absent;
    return {};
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
    if (version.empty() || id == "k0" || id == "manager" || id == "system") return version;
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
                       working_kernel(id) ? line("/run/smoke/k0-working") : "");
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
