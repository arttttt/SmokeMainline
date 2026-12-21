// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_store.hpp"

namespace k0 {
// Only complete, independently signed working plans are boot choices.
// A signed kit alone cannot authorize changing the selected slot.
struct Kernel {
    string folder, release, hash, choice;
    bool running = false, selected = false, embedded = false, previous = false;
    bool selectable = false, removable = false;
};

struct Inventory {
    string plan;
    std::vector<Kernel> items;
    unsigned invalid = 0;

    string describe() const {
        std::ostringstream out;
        out << hex(digest(plan)) << ' ' << invalid << '\n';
        for (auto &k : items)
            out << k.folder << ' ' << k.release << ' ' << hex(k.hash) << ' '
                << k.running << ' ' << k.selected << ' ' << k.embedded << ' '
                << k.previous << ' ' << k.selectable << ' ' << k.removable << '\n';
        return out.str();
    }
};

inline Slot inventory_slot(const string &folder, View kit) {
    string name = "/kernels/" + folder;
    check(kit.size() == 512 && name.size() < 64, "kernel directory");
    name.resize(64);
    return Slot(name + string(kit.substr(84, 64)) + string(kit.substr(276, 32)) + digest(kit));
}

inline bool single_plan(View plan, const Slot &slot, View key) {
    return !validate_plan(plan, key) && plan.substr(288, 32) == slot.hash &&
           field(plan.substr(128, 64), "/kernels/" + slot.folder) &&
           field(plan.substr(192, 64), slot.release) && plan.substr(256, 32) == slot.archive;
}

inline Inventory inventory(const Tree &tree, View key, const Running &boot, View embedded_hash) {
    directory(tree.kernels);
    Inventory result;
    result.plan = tree.plan();
    View plan = result.plan;
    check(!validate_plan(plan, key), "trial plan in progress");
    Slot active(plan.substr(128, 192));
    boot_result(boot.result, plan, boot.release, false, false, boot.dev);
    string prior;
    auto previous = tree.kernels / "previous.bin";
    if (fs::exists(fs::symlink_status(previous))) {
        prior = read_file(previous, 576);
        check(!validate_plan(prior, key), "invalid previous plan");
    }
    std::set<string> releases, hashes;
    bool emergency = false, current = false;
    for (const auto &entry : fs::directory_iterator(tree.kernels)) {
        const auto dir = entry.path();
        if (dir.filename() == "plan.bin" || dir.filename() == "previous.bin") continue;
        try {
            directory(dir);
            auto kit = read_file(dir / "kit.bin", 512);
            auto slot = inventory_slot(dir.filename().string(), kit);
            tree.verify(slot, key, boot.dev);
            check(releases.insert(slot.release).second && hashes.insert(slot.hash).second,
                  "ambiguous kernel identity");
            Kernel k{slot.folder, slot.release, slot.hash, {}};
            k.running = slot.release == boot.release;
            k.selected = slot.folder == active.folder;
            check(k.running == k.selected && (!k.selected || single_plan(plan, slot, key)),
                  "inconsistent active kernel");
            k.embedded = View(kit).substr(344, 32) == embedded_hash;
            k.previous = !prior.empty() && single_plan(prior, slot, key);
            auto saved = dir / "select.bin";
            if (fs::exists(fs::symlink_status(saved))) {
                k.choice = read_file(saved, 576);
                check(single_plan(k.choice, slot, key), "incorrect selection plan");
            }
            if (k.selected) k.choice = result.plan;
            emergency |= k.embedded;
            current |= k.selected;
            result.items.push_back(std::move(k));
        } catch (const std::exception &) {
            ++result.invalid;
        }
    }
    check(current, "missing running kernel");
    // Older layouts have no explicit previous pointer. Keep the most recent
    // earlier working generation as a spare, without guessing from filenames.
    if (prior.empty()) {
        Kernel *spare = nullptr;
        for (auto &k : result.items)
            if (!k.selected && !k.choice.empty() && generation(k.choice) < generation(plan) &&
                (!spare || generation(k.choice) > generation(spare->choice))) spare = &k;
        if (spare) spare->previous = true;
    }
    bool spare = false;
    for (auto &k : result.items) spare |= k.previous && !k.selected && !k.choice.empty();
    for (auto &k : result.items) {
        k.selectable = !result.invalid && !k.selected && !k.choice.empty();
        k.removable = !result.invalid && emergency && spare && !k.selected && !k.previous && !k.embedded;
    }
    std::sort(result.items.begin(), result.items.end(), [](const Kernel &a, const Kernel &b) {
        if (a.running != b.running) return a.running;
        if (a.previous != b.previous) return a.previous;
        return a.folder < b.folder;
    });
    return result;
}

// The privileged caller holds the updater lock and has revalidated the
// installed loader, boot report, mounts and absence of an offline transition.
template<class Storage>
Inventory manage_kernel(Storage &store, View key, const Running &boot, View embedded_hash,
                   View expected, View target, bool remove) {
    auto list = inventory(store.tree, key, boot, embedded_hash);
    check(hex(digest(list.plan)) == expected, "selection changed");
    const auto &root = store.tree.kernels;
    auto found = std::find_if(list.items.begin(), list.items.end(),
                              [&](const Kernel &k) { return hex(k.hash) == target; });
    check(found != list.items.end() && (remove ? found->removable : found->selectable),
          "kernel is protected or unavailable");
    check(store.tree.plan() == list.plan, "plan changed");
    if (!remove) {
        auto old = root / list.items.front().folder / "select.bin";
        publish(old, list.plan, true);
        publish(root / "previous.bin", list.plan, true);
        store.plan(found->choice);
        check(store.tree.plan() == found->choice, "selection readback");
        list.plan = found->choice;
        for (auto &item : list.items) {
            item.selected = item.hash == found->hash;
            item.previous = item.running;
            item.selectable = item.removable = false;
        }
        return list;
    }
    // Never recursively erase a user-supplied path, shared modules on UDA
    // or the emergency image. Only unlink the known files of this APP kit.
    auto dir = root / found->folder;
    std::set<path> files{"kit.bin", "select.bin", sections[0], sections[1], sections[2]};
    for (auto &entry : fs::directory_iterator(dir))
        check(files.count(entry.path().filename()) && fs::is_regular_file(entry.symlink_status())
              && fs::hard_link_count(entry.path()) == 1, "unexpected kit contents");
    auto retired = root / (".retired-" + hex(found->hash));
    check(!fs::exists(fs::symlink_status(retired)), "unfinished deletion");
    fs::rename(dir, retired);
    flush(root);
    for (auto &file : files) fs::remove(retired / file);
    check(fs::remove(retired), "kernel directory not empty");
    flush(root);
    return inventory(store.tree, key, boot, embedded_hash);
}
} // namespace k0
