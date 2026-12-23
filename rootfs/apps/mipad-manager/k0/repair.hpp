// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "first.hpp"
#include "inventory.hpp"
#include <iostream>

namespace k0 {
template<class Test>
bool succeeds(Test test) {
    try {
        test();
        return true;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return false;
    }
}

// Keep every intact kernel, remove what would block kernel management and
// make sure that the emergency kernel is present. Select that kernel if
// it is new to this tablet or the current one is damaged.
inline void mend_app(const Tree &live, const Tree &staged, const SignedKernel &package) {
    auto plan = package.plan;
    succeeds([&] {
        auto current = live.plan();
        check(!validate_plan(current, package.key), "trial plan in progress");
        live.verify(Slot(View(current).substr(128, 192)), package.key, false);
        plan = current;
    });
    Slot active(View(plan).substr(128, 192));
    auto previous = live.kernels / "previous.bin";
    if (!succeeds([&] { check(!validate_plan(read_file(previous, 576), package.key), "previous plan"); }))
        fs::remove_all(previous);
    std::vector<path> entries;
    for (auto &entry : fs::directory_iterator(live.kernels)) {
        auto name = entry.path().filename();
        if (name != "plan.bin" && name != "previous.bin") entries.push_back(entry.path());
    }
    // Resolve duplicates in favor of the selected kernel.
    std::stable_partition(entries.begin(), entries.end(),
                          [&](const path &p) { return p.filename() == active.folder; });
    std::set<string> releases, hashes;
    bool emergency = false;
    for (auto &entry : entries) {
        bool keep = succeeds([&] {
            directory(entry);
            auto kit = read_file(entry / "kit.bin", 512);
            auto slot = inventory_slot(entry.filename().string(), kit);
            live.verify(slot, package.key, false);
            check(!releases.count(slot.release) && !hashes.count(slot.hash), "duplicate kernel");
            auto choice = entry / "select.bin";
            if (!succeeds([&] { check(single_plan(read_file(choice, 576), slot, package.key), "selection plan"); }))
                fs::remove_all(choice);
            releases.insert(slot.release);
            hashes.insert(slot.hash);
            emergency |= View(kit).substr(344, 32) == View(package.kit).substr(344, 32);
        });
        if (!keep) fs::remove_all(entry);
    }
    if (!emergency) {
        auto spare = package.slot();
        republish(live.proofs / spare.release, package.proof);
        copy_tree(staged.kernels / spare.folder, live.kernels / spare.folder);
        if (plan != package.plan) {
            republish(live.kernels / active.folder / "select.bin", plan);
            republish(previous, plan);
            plan = package.plan;
        }
    }
    republish(live.kernels / "plan.bin", plan);
    if (plan != package.plan) republish(live.kernels / active.folder / "select.bin", plan);
}
} // namespace k0
