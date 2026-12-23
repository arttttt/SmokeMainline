// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "text.hpp"
#include <array>
#include <stdexcept>
#include <string>

constexpr const char *app_id = "com.github.arttttt.MiPadManager";
constexpr const char *system_package = "smokemainline-system";

// Everything that differs between components only by value. Add a component
// here. Code that compares an ID is for behavior no other component has.
struct Component {
    const char *id, *title, *icon;
    const char *package; // Debian package with the installed version.
    const char *repository, *tag, *asset;
    bool dated; // The version is the release date. Otherwise it names a build.
};

constexpr std::array<Component, 5> components{{
    {"kernel", N_("component.kernel"), "system-run-symbolic", "smokemainline-kernel",
     "SmokeMainline", "kernel-", "kernel.zip", false},
    {"mesa", N_("component.mesa"), "video-display-symbolic", "mesa-libgallium",
     "SmokeMesa", "", "mesa.zip", false},
    {"system", N_("component.system"), "preferences-system-symbolic", system_package,
     "SmokeMainline", "system-", "smokemainline-system.deb", true},
    {"manager", N_("app.name"), app_id, "mipad-manager",
     "SmokeMainline", "manager-", "mipad-manager.deb", true},
    {"k0", N_("loader.title"), "drive-harddisk-symbolic", nullptr,
     "SmokeMainline", "k0-", "k0.json", true},
}};

inline std::string downloads(const Component &item) {
    return std::string("https://github.com/arttttt/") + item.repository + "/releases/download/";
}

inline const Component *find_component(const std::string &id) {
    for (auto &item : components)
        if (id == item.id) return &item;
    return nullptr;
}
inline const Component &component(const std::string &id) {
    auto item = find_component(id);
    return item ? *item : throw std::invalid_argument("component");
}
