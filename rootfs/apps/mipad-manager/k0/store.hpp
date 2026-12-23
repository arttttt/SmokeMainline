// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "trial.hpp"
#include <cerrno>
#include <filesystem>
#include <fstream>
#include <fcntl.h>
#include <unistd.h>
#include <set>
#include <sstream>
#include <vector>

namespace k0 {
namespace fs = std::filesystem;
using fs::path;
constexpr const char *sections[] = {"zImage", "initramfs.cpio.gz", "board.dtb"};

inline string read_file(const path &file, uintmax_t limit) {
    check(fs::is_regular_file(fs::symlink_status(file)), "expected regular file");
    auto size = fs::file_size(file);
    check(size <= limit, "k0 file too large");
    std::ifstream input(file, std::ios::binary);
    string bytes(size, '\0');
    check(input.read(bytes.data(), size) && input.peek() == EOF && !input.bad(), "k0 read");
    return bytes;
}

inline void flush(const path &file) {
    int fd = open(file.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    check(fd >= 0, "k0 open for sync");
    int rc = fsync(fd);
    check(close(fd) == 0 && !rc, "k0 sync");
}

inline void publish(const path &dest, View bytes, bool retry = false) {
    auto tmp = dest;
    tmp += ".new";
    int fd = open(tmp.c_str(), O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL | O_NOFOLLOW, 0644);
    if (fd < 0 && retry && errno == EEXIST) {
        check(read_file(tmp, bytes.size()) == bytes && fs::hard_link_count(tmp) == 1,
              "conflicting k0 temporary file");
        flush(tmp);
    } else {
        check(fd >= 0, "k0 create");
        bool ok = write(fd, bytes.data(), bytes.size()) == ssize_t(bytes.size()) && !fsync(fd);
        check(close(fd) == 0 && ok && read_file(tmp, bytes.size()) == bytes, "k0 write");
    }
    fs::rename(tmp, dest);
    flush(dest.parent_path());
}

// Write a file again after an interruption. Its old temporary copy may be
// incomplete or belong to another installation.
inline void republish(const path &dest, View bytes) {
    fs::remove(dest.string() + ".new");
    publish(dest, bytes);
}

inline void directory(const path &dir) {
    check(fs::is_directory(fs::symlink_status(dir)), "expected k0 directory");
}

// The top-level directory stays private until all files and directories
// are durable. Resume only an exact subset of the verified incoming tree.
inline void fill_stage(const path &source, const path &temp, bool resume_prefix) {
    if (!fs::create_directory(temp)) directory(temp);
    for (const auto &entry : fs::directory_iterator(temp)) {
        auto expected = source / entry.path().filename();
        auto type = entry.symlink_status().type();
        check((type == fs::file_type::regular || type == fs::file_type::directory) &&
              fs::symlink_status(expected).type() == type, "foreign staging entry");
    }
    for (const auto &entry : fs::directory_iterator(source)) {
        auto target = temp / entry.path().filename();
        if (fs::is_directory(entry.symlink_status())) fill_stage(entry, target, resume_prefix);
        else {
            check(fs::is_regular_file(entry.symlink_status()), "unexpected k0 entry");
            if (fs::exists(fs::symlink_status(target))) {
                auto size = fs::file_size(entry);
                auto prefix = read_file(target, size);
                auto expected = read_file(entry, size);
                check(fs::hard_link_count(target) == 1 &&
                      expected.compare(0, prefix.size(), prefix) == 0, "conflicting staged file");
                if (prefix.size() < size) {
                    check(resume_prefix, "short staged file");
                    std::ofstream out(target, std::ios::binary | std::ios::app);
                    out.write(expected.data() + prefix.size(), size - prefix.size());
                    out.close();
                    check(out && read_file(target, size) == expected, "incomplete staged file");
                }
            } else fs::copy_file(entry, target);
            fs::permissions(target, fs::perms(0644));
            flush(target);
        }
    }
    fs::permissions(temp, fs::perms(0755));
    flush(temp);
}

inline void copy_tree(const path &source, const path &dest, bool resume_prefix = false) {
    directory(source);
    if (fs::exists(fs::symlink_status(dest))) {
        directory(dest); // Must pass full validation again before activation.
        flush(dest.parent_path()); // A previous rename may have preceded a failed sync.
        return;
    }
    // A signed release or folder identifier cannot begin with a dot.
    auto temp = dest.parent_path() / (".k0-" + dest.filename().string() + ".new");
    fill_stage(source, temp, resume_prefix);
    fs::rename(temp, dest);
    flush(dest.parent_path());
}

struct Tree {
    path kernels, modules, proofs;
    void (*check_mount)(const path &) = nullptr;

    string plan() const { return read_file(kernels / "plan.bin", 576); }

    // Authenticate the signed description without reading what it describes.
    unsigned identify(const Slot &slot, View key, bool dev) const {
        path dir = kernels / slot.folder;
        directory(dir);
        return validate_kit(read_file(dir / "kit.bin", 512), slot, key, dev);
    }

    unsigned verify(const Slot &slot, View key, bool dev) const {
        path dir = kernels / slot.folder;
        directory(dir);
        auto kit = read_file(dir / "kit.bin", 512);
        auto seq = validate_kit(kit, slot, key, dev);
        size_t remaining = 20 << 20;
        for (int i = 0; i < 3; ++i) {
            auto desc = View(kit).substr(340 + 36 * i, 36);
            auto bytes = read_file(dir / sections[i], i == 2 ? std::min<size_t>(2 << 20, remaining) : remaining);
            check(!bytes.empty() && bytes.size() == le32(desc) &&
                  matches(bytes, desc.substr(4)), "k0 section");
            remaining -= bytes.size();
        }

        path root = modules / slot.release;
        directory(root);
        if (check_mount) check_mount(root);
        std::set<string> names, objects;
        for (const auto &entry : fs::recursive_directory_iterator(root)) {
            if (check_mount) check_mount(entry.path());
            if (fs::is_directory(entry.symlink_status())) continue;
            auto name = entry.path().lexically_relative(root).generic_string();
            check(fs::is_regular_file(entry.symlink_status()) && names.size() < 4096 &&
                  name.find_first_of("\r\n") == string::npos, "module path");
            names.insert(name);
            if (entry.path().extension() == ".ko") objects.insert(name);
        }
        check(!objects.empty(), "missing modules");
        string index;
        remaining = 128 << 20;
        for (auto &name : names) {
            auto bytes = read_file(root / name, remaining);
            remaining -= bytes.size();
            index += hex(digest(bytes)) + "  lib/modules/" + slot.release + "/" + name + "\n";
        }
        if (dev) {
            check(matches(index, View(kit).substr(308, 32)), "development modules");
        } else {
            if (check_mount) check_mount(proofs / slot.release);
            auto proof = read_file(proofs / slot.release, 136);
            check(proof.size() == 136 && signed_record(proof, key) &&
                  proof.substr(0, 72) == string("K0MOD\1\0\0", 8) + slot.hash + digest(index),
                  "module signature");
        }
        std::ifstream deps(root / "modules.dep");
        string line;
        while (std::getline(deps, line)) {
            auto colon = line.find(':');
            check(colon != string::npos && objects.erase(line.substr(0, colon)), "module list");
            std::istringstream paths(line.substr(colon + 1));
            string item;
            while (paths >> item) check(names.count(item), "missing dependency");
        }
        check(deps.eof() && objects.empty(), "missing modules.dep entries");
        return seq;
    }
};

struct Pair {
    string a, b;
    bool operator==(const Pair &other) const { return a == other.a && b == other.b; }
};

struct Running {
    string result, release;
    bool dev;
};

inline void copy_kit(const Tree &live, const Tree &incoming, const Slot &slot, View key, bool dev) {
    copy_tree(incoming.modules / slot.release, live.modules / slot.release, dev);
    if (!dev) {
        auto proof = read_file(incoming.proofs / slot.release, 136);
        auto target = live.proofs / slot.release;
        if (fs::exists(fs::symlink_status(target))) {
            check(read_file(target, 136) == proof, "proof conflict");
            flush(live.proofs);
        } else publish(target, proof, true);
    }
    copy_tree(incoming.kernels / slot.folder, live.kernels / slot.folder, dev);
    live.verify(slot, key, dev);
}

// Storage owns the update lock across all steps. Publishing a plan includes
// syncing the containing directory and closing the filesystem for raw I/O.
template<class Storage>
void install_trial(Storage &store, const Tree &incoming, View key, const Running &boot) {
    const Tree &live = store.tree;
    auto old = live.plan();
    bool pair = validate_plan(old, key);
    auto before = store.read_pair();
    bool promoted = pair && before == Pair{sector(old, 2), sector(old, 1)};
    bool exhausted = pair && before == Pair{sector(old, 0), sector(old, 1)};
    check(!pair || promoted || exhausted, "unknown or unspent attempt");
    boot_result(boot.result, old, boot.release, promoted, false, boot.dev, exhausted);
    auto next = incoming.plan();
    auto checkpoint = read_file(incoming.proofs / "working.bin", 576);
    bool resume = old == checkpoint;
    check(validate_plan(next, key) && !validate_plan(checkpoint, key) &&
          (resume || generation(next) > generation(old)) && generation(next) == generation(checkpoint) &&
          checkpoint.substr(128, 192) == next.substr(128, 192) &&
          old.substr(promoted ? 320 : 128, 192) == next.substr(128, 192), "wrong k0 transition");
    Slot working(View(next).substr(128, 192)), trial(View(next).substr(320, 192));
    if (exhausted)
        check(trial.hash != old.substr(480, 32) && trial.release != Slot(View(old).substr(320, 192)).release,
              "cannot rearm the failed kernel");
    // Only the exact signed transition that wrote the checkpoint may
    // finish it. A checkpoint alone has no record of the intended trial.
    auto journal = live.proofs / "transition.pending";
    auto fresh = sector(next, 0);
    auto intent = digest(checkpoint) + digest(next);
    if (resume) {
        auto saved = read_file(journal, 1664);
        check(saved.size() == 1664 && saved.substr(0, 64) == intent, "different pending transition");
        View prior = View(saved).substr(64, 576);
        Pair start{saved.substr(640, 512), saved.substr(1152)};
        bool two = validate_plan(prior, key);
        bool accepted = two && start == Pair{sector(prior, 2), sector(prior, 1)};
        bool failed = two && start == Pair{sector(prior, 0), sector(prior, 1)};
        check(generation(prior) < generation(next) &&
              prior.substr(accepted ? 320 : 128, 192) == View(next).substr(128, 192) &&
              (accepted || failed || (!two && start == Pair{string(512, 0), string(512, 0)})),
              "invalid previous attempt state");
        if (failed)
            check(trial.hash != prior.substr(480, 32) &&
                  trial.release != Slot(prior.substr(320, 192)).release, "spent attempt");
        check(before == start || before == Pair{fresh, start.b} || before == Pair{fresh, fresh},
              "unexpected sector during resume");
    } else if (!pair) {
        check(before == Pair{string(512, 0), string(512, 0)}, "unrecognized attempt sectors");
    }
    auto previous = live.verify(working, key, boot.dev);
    auto sequence = incoming.verify(trial, key, boot.dev);
    check(boot.dev || sequence > previous, "kernel downgrade");

    copy_kit(live, incoming, trial, key, boot.dev);
    check(live.plan() == old && store.read_pair() == before, "k0 plan changed");
    // A cut here leaves either the old plan or a signed working-only plan.
    // Once the checkpoint is visible no existing state can grant an attempt.
    if (!resume) {
        publish(journal, intent + old + before.a + before.b, true);
        store.plan(checkpoint);
    }
    check(live.plan() == checkpoint && store.read_pair() == before, "checkpoint changed");
    if (before.a != fresh) {
        auto after = store.write_sector(0, fresh, &before);
        check(after == Pair{fresh, before.b}, "unexpected second attempt sector");
        before = after;
    }
    if (before.b != fresh) store.write_sector(1, fresh, &before);
    check(store.read_pair() == Pair{fresh, fresh} && live.plan() == checkpoint, "k0 prepare");
    store.plan(next);
    check(live.plan() == next, "k0 plan readback");
    fs::remove(journal);
    flush(live.proofs);
}

template<class Storage, class Healthy>
unsigned confirm(Storage &store, View key, const Running &boot, Healthy healthy) {
    auto plan = store.tree.plan();
    check(validate_plan(plan, key), "no k0 trial");
    boot_result(boot.result, plan, boot.release, true, true, boot.dev);
    Pair spent{sector(plan, 0), sector(plan, 1)};
    check(store.read_pair() == spent && healthy(), "not a healthy pending boot");
    auto seq = store.tree.verify(Slot(View(plan).substr(320, 192)), key, boot.dev);
    auto accepted = sector(plan, 2);
    check(store.tree.plan() == plan && store.read_pair() == spent && healthy(), "expired or changed trial");
    auto result = store.write_sector(0, accepted, &spent);
    check(result == Pair{accepted, spent.b}, "confirmation readback");
    return seq;
}
} // namespace k0
