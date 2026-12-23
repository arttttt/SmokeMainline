// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "components.hpp"
#include "files.hpp"
#include <map>
#include <sstream>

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
                              "smokemainline-*", component("mesa").package, component("manager").package, nullptr};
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
