// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "device.hpp"
#include "inventory.hpp"
#include "replacement.hpp"
#include "app.hpp"
#include "reboot.hpp"
#include <iostream>
#include <optional>

namespace k0 {
inline const path backup = paths::data / "k0-original";
inline const path saved_loader = paths::data / "k0-previous";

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

// Find the update record that describes LNX. It is empty for an image of
// the first installation and missing if LNX matches neither side.
inline std::optional<path> loader_proof(Installed &installed, const string &image, bool first) {
    directory(saved_loader);
    check_uda_path(saved_loader);
    check(read_file(saved_loader / "identity", 512) == installed.identity + "\n" + installed.pin,
          "unverified previous LNX");
    auto full = hex(digest(image));
    auto update = saved_loader / "update.k0", prior = saved_loader / "prior.k0";
    auto before = saved_loader / "before.sha256", after = saved_loader / "after.sha256";
    if (fs::exists(after)) {
        installed.replaced = read_file(after, 64) == full;
        if (installed.replaced) return update;
        if (!fs::exists(before) || read_file(before, 64) != full) return {};
        if (fs::exists(prior)) return prior;
        return first ? path() : update;
    }
    // Previous Manager releases kept an entire LNX. Validate it once
    // before switching to the compact record on a successful boot.
    Replacement record(read_file(update, install_limit), release_key());
    auto saved = read_file(saved_loader / "LNX.img", image.size());
    check(saved.size() == image.size() &&
          read_file(saved_loader / "LNX.sha256", 128) == hex(digest(saved)) + "  LNX.img\n",
          "unverified previous LNX");
    auto version = recorded_version(record, saved, image, installed.key, installed.dev);
    if (version.empty()) return {};
    installed.replaced = version == record.to;
    return update;
}

// Verify the plan in APP, the kernel that it selects and the running boot.
inline string running_plan(const Installed &installed, const Running &boot) {
    Device inspect(installed.pin, false);
    auto plan = inspect.tree.plan();
    check(!validate_plan(plan, installed.key), "unexpected working plan");
    Slot selected(View(plan).substr(128, 192));
    if (!boot.dev && plan != installed.plan) {
        directory(inspect.tree.kernels / selected.folder);
        check(read_file(inspect.tree.kernels / selected.folder / "select.bin", 576) == plan,
              "unknown working plan");
    }
    boot_result(boot.result, plan, boot.release, false, false, boot.dev);
    inspect.tree.verify(selected, installed.key, boot.dev);
    inspect.finish();
    return plan;
}

// The installation record remains the source of the original public APP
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
        first = std::make_unique<First>(
            Installation::read(read_file(backup / "installer.k0", install_limit), release_key(), image));
        check(first->key == result.key, "original APP key");
    }
    if (fs::exists(saved_loader)) {
        auto proof = loader_proof(result, image, bool(first));
        if (!proof) return result;
        if (!proof->empty()) {
            result.proof = read_file(*proof, install_limit);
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
    result.plan = running_plan(result, boot);
    result.state = boot.dev ? "development" : "working";
    return result;
}

inline void write_inventory(const Inventory &list) {
    publish(paths::k0_kernels, list.describe());
    fs::permissions(paths::k0_kernels, fs::perms(0644));
}

inline bool kernels_busy() {
    for (const auto &file : {path("/system-update"), path("/run/smoke/k0-trial"),
                             paths::data / "pending", proofs / "transition.pending"})
        if (fs::exists(fs::symlink_status(file))) return true;
    return false;
}

inline bool manual_layout(Device &store, const string &pin) {
    if (pin.rfind("app-working-v1 ", 0) == 0) return true;
    if (pin.rfind("app-tail-v1 ", 0) != 0) return false;
    auto state = store.read_pair();
    return zero(state.a) && zero(state.b);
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

// A standalone kernel without any k0 records.
inline string plain_state(const path &lnx, const string &image) {
    std::istringstream input(image);
    check(standalone_boot(input) && read_text(lnx / "ro") == "0", "ambiguous boot");
    auto hash = hex(digest(View(image).substr(0, original_size(image))));
    std::ifstream result(paths::result);
    string component, state;
    int code;
    if (result >> component >> state >> code && component == "k0" && state == "error")
        return "error " + std::to_string(code) + " " + hash;
    return "plain " + hash;
}

// Record only a running, verified version. A manual rollback must not
// reopen an older offer from the release channel.
inline void record_sequence(unsigned highest) {
    auto file = paths::data / "kernel.sequence";
    unsigned prior = 0;
    if (fs::exists(file)) {
        auto text = read_text(file);
        auto value = std::stoul(text);
        check(value && value <= INT32_MAX && std::to_string(value) == text, "invalid kernel sequence");
        prior = unsigned(value);
    }
    if (highest > prior) publish(file, std::to_string(highest), true);
    publish(paths::k0_working, std::to_string(std::max(highest, prior)));
    fs::permissions(paths::k0_working, fs::perms(0644));
}

// Publish the kernels in APP and finish the installation that started this
// boot. Returns false when APP cannot be managed and needs to be restored.
inline bool publish_kernels(const Installed &installed, View image, bool pending) {
    Device store(installed.pin, false);
    // The running kernel is already verified. Hashing the others here would
    // hold up the login screen, so selection checks its target.
    auto list = inventory(store.tree, installed.key, running(), installed.emergency, false);
    bool busy = kernels_busy(), manual = manual_layout(store, installed.pin);
    store.finish();
    if (busy || !manual)
        for (auto &item : list.items) item.selectable = item.removable = false;
    write_inventory(list);
    if (busy) return true;
    if (!manual || list.invalid) return false;
    finish_loader(installed, image);
    if (pending) {
        fs::remove(awaiting);
        flush(awaiting.parent_path());
    }
    if (installed.dev) return true;
    if (std::none_of(list.items.begin(), list.items.end(), [](const Kernel &k) { return k.embedded; })) return false;
    record_sequence(std::max(list.running_sequence, installed.initial_sequence));
    return true;
}

// The outcome of the last loader update belongs to the image it wrote.
inline string update_result(const Installed &installed) {
    std::ifstream saved(paths::result);
    string component, state, value;
    if (!(saved >> component >> state >> value) || component != "k0-update") return {};
    if (state == "written" && value == installed.image_hash) return " updated";
    return state == "error" ? " failed " + value : string();
}

inline string boot_state() {
    if (diagnostic_boot()) return "diagnostic";
    auto lnx = partition("LNX");
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto image = read_lnx(media);
    std::unique_ptr<BootReceipt> receipt;
    auto interrupted = [&] { return receipt && receipt->update ? "update-interrupted" : "interrupted"; };
    if (fs::exists(fs::symlink_status(awaiting))) {
        receipt = std::make_unique<BootReceipt>(BootReceipt::parse(read_file(awaiting, 165)));
        auto phase = receipt->phase(boot_id(), image);
        if (read_text(lnx / "ro") != "1" || phase == BootReceipt::Phase::WrongImage) return interrupted();
        if (phase == BootReceipt::Phase::Restart) return "reboot";
    }
    if (unmanaged()) return plain_state(lnx, image);
    auto result = installed_loader(lnx, media, image);
    if (result.state == "working" || result.state == "development") {
        if (receipt && !receipt->matches_boot(result.replaced, result.identity, result.pin, result.plan))
            return interrupted();
        bool managed = false;
        try { managed = publish_kernels(result, image, bool(receipt)); }
        catch (const std::exception &error) { std::cerr << "kernel inventory: " << error.what() << '\n'; }
        if (!managed && !result.dev) return "damaged";
    }
    if (receipt && fs::exists(awaiting) && result.state != "embedded") return interrupted();
    if (result.state == "interrupted" && fs::exists(saved_loader)) return "update-interrupted";
    return result.status() + update_result(result);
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
    fs::remove(paths::k0_kernels);
    fs::remove(paths::k0_working);
    auto write = [](const string &state) {
        publish(paths::k0_status, state + "\n");
        fs::permissions(paths::k0_status, fs::perms(0644));
    };
    // The service has a time limit. Leave a usable answer if it expires.
    write(restorable("unknown"));
    write(inspect_boot());
}

} // namespace k0
