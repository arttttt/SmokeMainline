// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "state.hpp"

// Selecting, removing and installing kernels under a running k0.
namespace k0 {
template<class Action>
void change_working(Action action) {
    check(!kernels_busy(), "another update is pending");
    auto lnx = partition("LNX");
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto installed = installed_loader(lnx, media, read_lnx(media));
    check(installed.state == "development" || installed.state == "working", "inactive k0");
    auto boot = running();
    // Never open LNX for writing or modify attempt records.
    Device inspect(installed.pin, false);
    check(manual_layout(inspect, installed.pin), "outstanding k0 attempt");
    inspect.finish();
    Device store(installed.pin, true);
    check(!kernels_busy() && store.tree.plan() == installed.plan, "changed k0 layout");
    check_uda_path(store.tree.modules);
    if (!boot.dev) check_uda_path(store.tree.proofs);
    action(store, installed, boot);
    store.finish();
}

// The package manager still lists the modules of the original kernel.
inline bool packaged_modules(const string &release) {
    std::ifstream list("/var/lib/dpkg/info/smokemainline-kernel.list");
    string line;
    while (std::getline(list, line))
        if (line == "/usr/lib/modules/" + release) return true;
    return false;
}

inline void kernel_action(View expected, View target, bool remove) {
    Inventory list;
    change_working([&](Device &store, const Installed &installed, const Running &boot) {
        list = manage_kernel(store, installed.key, boot, installed.emergency, expected, target, remove,
                             packaged_modules);
    });
    if (!remove) fs::remove(paths::k0_working);
    write_inventory(list);
}

inline void update_working(const Tree &incoming) {
    change_working([&](Device &store, const Installed &installed, const Running &boot) {
        check(installed.state == "working" && !boot.dev, "public k0 required");
        install_working(store, incoming, installed.key, boot, installed.emergency);
    });
    fs::remove(paths::k0_working);
}
} // namespace k0
