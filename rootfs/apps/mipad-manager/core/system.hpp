// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "status.hpp"
#include <set>
#include <vector>
#include <stdexcept>

struct Asset {
    string filename, checksum, version;
    long size;
};

struct SystemPlan {
    std::vector<Asset> downloads;
    std::vector<string> remove;
    string actions;
};

constexpr char system_prefix[] = "smokemainline-system-";
inline bool managed_name(const string &name) {
    return name.rfind(system_prefix, 0) == 0 && name.size() > sizeof(system_prefix) - 1 &&
           name[sizeof(system_prefix) - 1] != '-' &&
           name.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789-") == string::npos;
}

// The inventory shipped by the previous release records ownership, while
// dpkg tells us what is installed now. Never infer retirement from absence.
using Inventory = std::map<string, string>;
inline Inventory read_inventory() {
    Inventory result;
    std::ifstream input("/usr/share/smokemainline/system-packages");
    if (!input && installed("system") != absent) throw std::runtime_error("missing inventory");
    string name, version;
    while (input >> name >> version) {
        if (!managed_name(name) || !result.emplace(name, version).second)
            throw std::runtime_error("invalid inventory");
    }
    return result;
}

inline SystemPlan plan_system(const std::vector<Asset> &packages, const Inventory &owned,
                              const PackageStates &local) {
    SystemPlan plan;
    std::set<string> seen;
    auto action = [&](const string &text) {
        if (!plan.actions.empty()) plan.actions += "\n";
        plan.actions += text;
    };
    for (const auto &pkg : packages) {
        auto name = pkg.filename.substr(0, pkg.filename.size() - 4);
        if (!managed_name(name) || name + ".deb" != pkg.filename || !seen.insert(name).second)
            throw std::runtime_error("invalid system package name");
        auto short_name = name.substr(sizeof(system_prefix) - 1);
        auto it = local.find(name);
        bool present = it != local.end() && it->second.state != "config-files" &&
                       it->second.state != "not-installed";
        if (pkg.version == "remove" && (!present || !owned.count(name))) continue;
        // dpkg records the source only after it has unpacked the files.
        if (present && it->second.state != "half-installed" && it->second.source != system_package)
            throw std::runtime_error("unexpected package owner");
        if (pkg.version == "remove") {
            if (owned.at(name) != it->second.version)
                throw std::runtime_error("locally changed package");
            plan.remove.push_back(name);
            action("− " + short_name + " " + it->second.version);
        } else if (!present || it->second.state != "installed" || it->second.version != pkg.version) {
            plan.downloads.push_back(pkg);
            if (present) action(short_name + " " + it->second.version + " → " + pkg.version);
            else action("+ " + short_name + " " + pkg.version);
        }
    }
    for (const auto &item : owned)
        if (!seen.count(item.first)) throw std::runtime_error("missing retirement decision");
    return plan;
}
