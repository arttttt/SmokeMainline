// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_device.hpp"
#include "k0_inventory.hpp"
#include "k0_update.hpp"
#include "k0_prepare.hpp"
#include "k0_reboot.hpp"
#include <iostream>

namespace k0 {
inline const path backup = "/var/lib/mipad-manager/k0-original";
inline const path saved_loader = backup.parent_path() / "k0-previous";
inline const path status_file = "/run/smoke/k0-status";

inline string read_lnx(const File &lnx) {
    auto bytes = lnx.size();
    check(bytes <= 64 << 20, "unexpected LNX capacity");
    return lnx.read(0, bytes);
}

inline bool diagnostic_boot() {
    return fs::exists(chosen.parent_path() / "k0,probe");
}

inline bool unmanaged() {
    if (diagnostic_boot()) return false;
    return !fs::exists(config) && !fs::exists(saved_loader) && !fs::exists(backup) && !fs::exists(chosen) &&
           !fs::exists(chosen.parent_path() / "k0,signed-plan");
}

struct Installed {
    string state, version, image_hash, key, plan, identity, pin, fallback;
    string emergency, proof;
    bool replaced = false;
    unsigned initial_sequence = 0;
    bool dev = false;

    string status() const {
        if (state != "working" && state != "development")
            return state == "embedded" ? state + " " + version : state;
        return state + " " + version + " " + image_hash + " " + hex(digest(key));
    }
};

// The signed installer remains the source of the original public APP
// composition. Only the LNX fingerprint and loader version can advance.
inline Installed installed_loader(const path &lnx, const File &media, const string &image) {
    Installed result;
    check(!diagnostic_boot(), "diagnostic boot");
    result.state = "interrupted";
    if (!fs::exists(config) || !fs::exists(config / "working-only") || !fs::exists(chosen)) {
        result.state = fs::exists(backup) ? "interrupted" : "unknown";
        return result;
    }
    check(read_text(lnx / "ro") == "1", "LNX protection missing");
    result.identity = app_identity(lnx, media);
    auto boot = running();
    result.dev = boot.dev;
    result.pin = read_text(config / "layout");
    result.key = read_file(config / "k0-public.raw", 32);
    result.version = "-";
    auto size = original_size(image);
    check(size <= image.size(), "truncated installed boot image");
    auto actual = digest(View(image).substr(0, size));
    result.image_hash = hex(actual);
    std::unique_ptr<First> first;
    if (boot.dev) {
        check(!fs::exists(backup), "unexpected public installer on development tablet");
    } else {
        if (!fs::exists(backup / "installer.k0")) return result;
        first = std::make_unique<First>(read_file(backup / "installer.k0", install_limit), release_key());
        check(first->key == result.key, "original APP key");
    }
    if (fs::exists(saved_loader)) {
        directory(saved_loader);
        check_uda_path(saved_loader);
        check(read_file(saved_loader / "identity", 512) == result.identity + "\n" + result.pin,
              "unverified previous LNX");
        auto full = hex(digest(image));
        auto proof = saved_loader / "update.k0";
        if (fs::exists(saved_loader / "after.sha256")) {
            result.replaced = read_file(saved_loader / "after.sha256", 64) == full;
            if (!result.replaced) {
                if (!fs::exists(saved_loader / "before.sha256") || read_file(saved_loader / "before.sha256", 64) != full) return result;
                if (fs::exists(saved_loader / "prior.k0")) proof = saved_loader / "prior.k0";
                else if (first) proof.clear(); // The first installation is its own proof.
            }
        } else {
            // Previous Manager releases kept an entire LNX. Validate it once
            // before switching to the compact record on a successful boot.
            Replacement record(read_file(proof, install_limit), release_key());
            auto saved = read_file(saved_loader / "LNX.img", image.size());
            check(saved.size() == image.size() &&
                  read_file(saved_loader / "LNX.sha256", 128) == hex(digest(saved)) + "  LNX.img\n",
                  "unverified previous LNX");
            auto version = recorded_version(record, saved, image, result.key, result.dev);
            if (version.empty()) return result;
            result.replaced = version == record.to;
        }
        if (!proof.empty()) {
            result.proof = read_file(proof, install_limit);
            result.version = identify_loader(result.proof, release_key(), image, result.key, result.dev,
                                             first.get(), result.fallback, result.emergency);
        }
    }
    if (first) {
        if (result.fallback.empty()) {
            result.version = first->version;
            result.fallback = first->source;
        } else {
            check(result.fallback == first->source, "different emergency kernel");
            first->target = actual; // independently verified by identify_loader
        }
        result.emergency = first->kit.substr(344, 32);
        result.initial_sequence = le32(View(first->kit).substr(8, 4));
        if (actual != first->target || (known_report(boot.result) && boot.result[5] == 2)) {
            result.state = first_status(*first, image, boot.result, boot.release);
            return result;
        }
        result.plan = first->plan;
    }
    Device inspect(result.pin, false);
    auto plan = inspect.tree.plan();
    check(!validate_plan(plan, result.key), "unexpected working plan");
    if (!boot.dev && plan != result.plan) {
        Slot selected(View(plan).substr(128, 192));
        directory(inspect.tree.kernels / selected.folder);
        check(read_file(inspect.tree.kernels / selected.folder / "select.bin", 576) == plan,
              "unknown working plan");
    }
    boot_result(boot.result, plan, boot.release, false, false, boot.dev);
    inspect.tree.verify(Slot(View(plan).substr(128, 192)), result.key, boot.dev);
    inspect.finish();
    result.plan = plan;
    result.state = boot.dev ? "development" : "working";
    return result;
}

inline const path list_file = "/run/smoke/k0-kernels";
inline const path working_file = "/run/smoke/k0-working";

inline void write_inventory(const Inventory &list) {
    publish(list_file, list.describe());
    fs::permissions(list_file, fs::perms(0644));
}

inline bool kernels_busy() {
    for (const auto &file : {path("/system-update"), path("/run/smoke/k0-trial"),
                             backup.parent_path() / "pending", proofs / "transition.pending"})
        if (fs::exists(fs::symlink_status(file))) return true;
    return false;
}

inline bool manual_layout(Device &store, const string &pin) {
    if (pin.rfind("app-working-v1 ", 0) == 0) return true;
    if (pin.rfind("app-tail-v1 ", 0) != 0) return false;
    auto state = store.read_pair();
    return zero(state.a) && zero(state.b);
}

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
    if (!remove) fs::remove(working_file);
    write_inventory(list);
}

inline void update_working(const Tree &incoming) {
    change_working([&](Device &store, const Installed &installed, const Running &boot) {
        check(installed.state == "working" && !boot.dev, "public k0 required");
        install_working(store, incoming, installed.key, boot, installed.emergency);
    });
    fs::remove(working_file);
}

// Keep temporary recovery images through the first verified APP boot.
// The signed records remain sufficient to authenticate subsequent boots.
inline void finish_loader(const Installed &installed, View image) {
    if (installed.replaced) {
        if (!fs::exists(saved_loader / "after.sha256"))
            publish(saved_loader / "after.sha256", hex(digest(image)), true);
        flush(saved_loader);
        for (auto name : {"LNX.img", "LNX.sha256", "prior.k0", "before.sha256"})
            fs::remove(saved_loader / name);
        flush(saved_loader);
    }
    if (!installed.dev && fs::exists(backup / "LNX.img")) {
        check_uda_path(backup);
        fs::remove(backup / "LNX.img");
        fs::remove(backup / "LNX.sha256");
        flush(backup);
    }
}

inline string boot_state() {
    if (diagnostic_boot()) return "diagnostic";
    auto lnx = partition("LNX");
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto image = read_lnx(media);
    std::unique_ptr<BootReceipt> receipt;
    if (fs::exists(fs::symlink_status(awaiting))) {
        receipt = std::make_unique<BootReceipt>(BootReceipt::parse(read_file(awaiting, 165)));
        auto phase = receipt->phase(boot_id(), image);
        if (read_text(lnx / "ro") != "1" || phase == BootReceipt::Phase::WrongImage)
            return receipt->update ? "update-interrupted" : "interrupted";
        if (phase == BootReceipt::Phase::Restart) return "reboot";
    }
    if (unmanaged()) {
        std::istringstream input(image);
        check(standalone_boot(input) && read_text(lnx / "ro") == "0", "ambiguous boot");
        auto hash = hex(digest(View(image).substr(0, original_size(image))));
        std::ifstream result(backup.parent_path() / "result");
        string component, state;
        int code;
        if (result >> component >> state >> code && component == "k0" && state == "error")
            return "error " + std::to_string(code) + " " + hash;
        return "plain " + hash;
    }
    auto result = installed_loader(lnx, media, image);
    if (result.state == "working" || result.state == "development") {
        if (receipt && !receipt->matches_boot(result.replaced, result.identity, result.pin, result.plan))
            return receipt->update ? "update-interrupted" : "interrupted";
        bool managed = false;
        try {
            Device store(result.pin, false);
            // The running kernel was verified above. Hashing the others here
            // would hold up the login screen, so selection checks its target.
            auto list = inventory(store.tree, result.key, running(), result.emergency, false);
            bool restricted = kernels_busy() || !manual_layout(store, result.pin);
            store.finish();
            if (restricted)
                for (auto &item : list.items) item.selectable = item.removable = false;
            write_inventory(list);
            managed = restricted && kernels_busy();
            if (!restricted && !list.invalid) {
                finish_loader(result, image);
                if (receipt) {
                    fs::remove(awaiting);
                    flush(awaiting.parent_path());
                }
            }
            if (!restricted && !result.dev && !list.invalid &&
                std::any_of(list.items.begin(), list.items.end(), [](const Kernel &k) { return k.embedded; })) {
                // Record only a running, verified version. A manual rollback
                // must not reopen an older offer from the release channel.
                auto sequence = backup.parent_path() / "kernel.sequence";
                auto highest = std::max(list.running_sequence, result.initial_sequence);
                unsigned prior = 0;
                if (fs::exists(sequence)) {
                    auto text = read_text(sequence);
                    auto value = std::stoul(text);
                    check(value && value <= INT32_MAX && std::to_string(value) == text, "invalid kernel sequence");
                    prior = unsigned(value);
                    highest = std::max(highest, prior);
                }
                if (highest > prior) publish(sequence, std::to_string(highest), true);
                publish(working_file, std::to_string(highest));
                fs::permissions(working_file, fs::perms(0644));
                managed = true;
            }
        } catch (const std::exception &error) {
            std::cerr << "kernel inventory: " << error.what() << '\n';
        }
        if (!managed && !result.dev) return "damaged";
    }
    if (receipt && fs::exists(awaiting) && result.state != "embedded")
        return receipt->update ? "update-interrupted" : "interrupted";
    if (result.state == "interrupted" && fs::exists(saved_loader)) return "update-interrupted";
    auto status = result.status();
    std::ifstream saved(backup.parent_path() / "result");
    string component, state, value;
    if (saved >> component >> state >> value && component == "k0-update") {
        if (state == "written" && value == result.image_hash)
            status += " updated";
        else if (state == "error")
            status += " failed " + value;
    }
    return status;
}

// Any state without a working installation has one remedy on a public
// tablet. Development loaders use another key and are repaired by hand.
inline string restorable(const string &state) {
    std::ifstream file(config / "profile");
    string profile;
    std::getline(file, profile);
    auto name = state.substr(0, state.find(' '));
    for (auto broken : {"unknown", "embedded", "damaged", "interrupted", "update-interrupted"})
        if (name == broken && profile != "dev") return "restore " + state;
    return state;
}

inline string inspect_boot() {
    try { return restorable(boot_state()); }
    catch (const std::exception &error) {
        std::cerr << "k0 status check failed: " << error.what() << '\n';
        return restorable("unknown");
    }
}

inline void report_status() {
    fs::remove(list_file);
    fs::remove(working_file);
    auto write = [](const string &state) {
        publish(status_file, state + "\n");
        fs::permissions(status_file, fs::perms(0644));
    };
    // The service has a time limit. Leave a usable answer if it expires.
    write(restorable("unknown"));
    write(inspect_boot());
}

// Keep the guard outside the dpkg-owned Manager files. Even an old
// mipad-offline.service must wait for LNX write protection.
inline void install_guard(const path &system, const path &files) {
    auto unit = system / "smoke-protect-lnx.service";
    auto link = system / "sysinit.target.wants" / unit.filename();
    auto dropin = system / "mipad-offline.service.d/10-protect-lnx.conf";
    for (auto &file : {unit, link, dropin})
        check(fs::symlink_status(file).type() == fs::file_type::not_found, "existing LNX policy");
    fs::create_directories(dropin.parent_path());
    fs::create_directories(link.parent_path());
    publish(unit, read_file(files / unit.filename(), 4096));
    publish(dropin, "[Unit]\nRequires=smoke-protect-lnx.service\nAfter=smoke-protect-lnx.service\n");
    fs::permissions(unit, fs::perms(0644));
    fs::permissions(dropin, fs::perms(0644));
    fs::create_symlink("../smoke-protect-lnx.service", link);
    flush(link.parent_path());
    flush(system);
}

inline void remove_guard(const path &system) {
    for (auto name : {"smoke-protect-lnx.service", "sysinit.target.wants/smoke-protect-lnx.service",
                      "mipad-offline.service.d/10-protect-lnx.conf"})
        fs::remove(system / name);
}

inline void write_config(const First &package, const string &pin) {
    auto dir = config.parent_path();
    if (fs::create_directories(dir)) fs::permissions(dir, fs::perms(0755));
    directory(dir);
    check_uda_path(dir);
    auto next = dir / "k0.new";
    fs::remove_all(next);
    check(fs::create_directory(next), "unfinished k0 config");
    auto write = [&](const char *name, View bytes) {
        publish(next / name, bytes);
        fs::permissions(next / name, fs::perms(0644));
    };
    path files = "/usr/share/mipad-manager";
    write("protect-lnx", read_file(files / "protect-lnx", 4096));
    write("layout", pin + "\n");
    write("profile", "public\n");
    write("k0-public.raw", package.key);
    write("working-only", package.version + "\n");
    fs::permissions(next, fs::perms(0755));
    flush(next);
    check(!fs::exists(config), "k0 already installed");
    fs::rename(next, config);
    flush(dir);
    install_guard("/etc/systemd/system", files);
}

} // namespace k0
