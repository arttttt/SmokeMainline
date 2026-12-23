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
    unsigned running_sequence = 0;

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

// Hashing every kernel and module tree takes most of a minute on a tablet
// with many kernels. Pass false when only the signed descriptions matter.
inline Inventory inventory(const Tree &tree, View key, const Running &boot, View embedded_hash,
                           bool contents = true) {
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
        // A staged copy is outside the signed slot namespace. Only
        // fill_stage may resume it, after checking every existing file.
        auto name = dir.filename().string();
        if (name.rfind(".retired-", 0) == 0) continue; // An interrupted removal.
        if ((name.rfind(".k0-kernel-", 0) == 0 || (boot.dev && name.rfind(".k0-dev-", 0) == 0)) &&
            name.compare(name.size() - 4, 4, ".new") == 0)
            continue;
        try {
            if (dir.filename() == "plan.bin.new" || dir.filename() == "previous.bin.new") {
                check(!validate_plan(read_file(dir, 576), key), "unfinished trial");
                continue;
            }
            directory(dir);
            auto kit = read_file(dir / "kit.bin", 512);
            auto slot = inventory_slot(dir.filename().string(), kit);
            auto sequence = contents ? tree.verify(slot, key, boot.dev) : tree.identify(slot, key, boot.dev);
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
            if (k.running) result.running_sequence = sequence;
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

template<class Storage>
void select_working(Storage &store, const Inventory &list, View choice) {
    const auto &root = store.tree.kernels;
    publish(root / list.items.front().folder / "select.bin", list.plan, true);
    publish(root / "previous.bin", list.plan, true);
    check(store.tree.plan() == list.plan, "changed working plan");
    store.plan(choice);
    check(store.tree.plan() == choice, "selection readback");
}

// A dev kit always has sequence 1. Its signed plan generation advances
// relative to the selected plan, independently of public release ordering.
template<class Storage>
void install_working(Storage &store, const Tree &incoming, View key, const Running &boot,
                     View embedded_hash, bool development = false) {
    auto old = store.tree.plan();
    auto next = incoming.plan();
    check(boot.dev == development && !validate_plan(old, key) && !validate_plan(next, key),
          "unexpected working profile");
    boot_result(boot.result, old, boot.release, false, false, development);
    Slot active(View(old).substr(128, 192)), target(View(next).substr(128, 192));
    auto sequence = incoming.verify(target, key, development);
    auto current = store.tree.verify(active, key, development);
    if (development) {
        check(generation(next) > generation(old), "stale development plan");
        // Old development runs may have left a module tree outside APP.
        // Authenticate it before adding a kit that would refer to it.
        if (fs::exists(fs::symlink_status(store.tree.modules / target.release))) {
            auto existing = incoming;
            existing.modules = store.tree.modules;
            existing.check_mount = store.tree.check_mount;
            existing.verify(target, key, true);
        }
        auto list = inventory(store.tree, key, boot, embedded_hash);
        check(!list.invalid && std::none_of(list.items.begin(), list.items.end(), [&](const Kernel &k) {
            return k.release == target.release && k.hash != target.hash;
        }), "conflicting development release");
    } else {
        check(sequence == generation(next) && sequence > current, "stale public release");
    }
    check(target.folder != active.folder && target.release != active.release &&
          target.archive != active.archive && target.hash != active.hash &&
          read_file(incoming.kernels / target.folder / "select.bin", 576) == next,
          "conflicting working update");
    copy_kit(store.tree, incoming, target, key, development);
    auto list = inventory(store.tree, key, boot, embedded_hash);
    check(!list.invalid && list.plan == old &&
          std::any_of(list.items.begin(), list.items.end(), [](const Kernel &k) { return k.embedded; }) &&
          std::any_of(list.items.begin(), list.items.end(), [&](const Kernel &k) {
              return k.selectable && k.hash == target.hash && k.choice == next;
          }), "incomplete working update");
    select_working(store, list, next);
}

// The kernel is already gone, so an interruption only leaves unused files.
inline void remove_modules(const Tree &tree, const string &release) {
    auto retired = tree.modules / (".retired-" + release);
    fs::remove_all(retired);
    fs::rename(tree.modules / release, retired);
    flush(tree.modules);
    fs::remove_all(retired);
    if (fs::remove(tree.proofs / release)) flush(tree.proofs);
}

// The privileged caller holds the updater lock and has revalidated the
// installed loader, boot report, mounts and absence of an offline transition.
template<class Storage>
Inventory manage_kernel(Storage &store, View key, const Running &boot, View embedded_hash,
                   View expected, View target, bool remove, bool (*packaged)(const string &) = nullptr) {
    auto list = inventory(store.tree, key, boot, embedded_hash, false);
    check(hex(digest(list.plan)) == expected, "selection changed");
    const auto &root = store.tree.kernels;
    auto found = std::find_if(list.items.begin(), list.items.end(),
                              [&](const Kernel &k) { return hex(k.hash) == target; });
    check(found != list.items.end() && (remove ? found->removable : found->selectable),
          "kernel is protected or unavailable");
    check(store.tree.plan() == list.plan, "plan changed");
    if (!remove) {
        store.tree.verify(Slot(View(found->choice).substr(128, 192)), key, boot.dev);
        select_working(store, list, found->choice);
        list.plan = found->choice;
        for (auto &item : list.items) {
            item.selected = item.hash == found->hash;
            item.previous = item.running;
            item.selectable = item.removable = false;
        }
        return list;
    }
    // Never recursively erase a user-supplied path or the emergency image.
    // Only unlink the known files of this APP kit.
    auto dir = root / found->folder;
    std::set<path> files{"kit.bin", "select.bin", sections[0], sections[1], sections[2]};
    for (auto &entry : fs::directory_iterator(dir))
        check(files.count(entry.path().filename()) && fs::is_regular_file(entry.symlink_status())
              && fs::hard_link_count(entry.path()) == 1, "unexpected kit contents");
    // Every installed kernel has its own release, so nothing else in APP
    // uses this module tree. Keep the one that belongs to a Debian package.
    const auto &tree = store.tree;
    auto modules = tree.modules / found->release;
    bool erase = fs::exists(fs::symlink_status(modules)) && !(packaged && packaged(found->release));
    if (erase) {
        directory(modules);
        if (tree.check_mount) {
            tree.check_mount(modules);
            for (auto &entry : fs::recursive_directory_iterator(modules))
                if (!fs::is_symlink(entry.symlink_status())) tree.check_mount(entry.path());
        }
    }
    auto retired = root / (".retired-" + hex(found->hash));
    fs::remove_all(retired);
    fs::rename(dir, retired);
    flush(root);
    for (auto &file : files) fs::remove(retired / file);
    check(fs::remove(retired), "kernel directory not empty");
    flush(root);
    if (erase) remove_modules(tree, found->release);
    list.items.erase(found);
    return list;
}
} // namespace k0
