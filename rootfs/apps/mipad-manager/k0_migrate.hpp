// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_device.hpp"
#include "k0_first.hpp"
#include "power.hpp"

namespace k0 {
inline const path backup = "/var/lib/mipad-manager/k0-original";
inline const path status_file = "/run/smoke/k0-status";

inline string read_lnx(const File &lnx) {
    auto bytes = lnx.size();
    check(bytes <= 64 << 20, "unexpected LNX capacity");
    return lnx.read(0, bytes);
}

inline bool unmanaged() {
    return !fs::exists(config) && !fs::exists(backup) && !fs::exists(chosen) &&
           !fs::exists(chosen.parent_path() / "k0,signed-plan");
}

inline string inspect_boot() {
    auto lnx = partition("LNX");
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto image = read_lnx(media);
    if (fs::exists(backup.parent_path() / "pending/initial.k0")) return "interrupted";
    if (unmanaged()) {
        std::istringstream input(image);
        check(standalone_boot(input) && read_text(lnx / "ro") == "0", "ambiguous boot");
        auto hash = hex(digest(View(image).substr(0, original_size(image))));
        std::ifstream result("/var/lib/mipad-manager/result");
        string component, state;
        int code;
        if (result >> component >> state >> code && component == "k0" && state == "error")
            return "error " + std::to_string(code) + " " + hash;
        return "plain " + hash;
    }
    if (!fs::exists(backup)) return "unknown";
    if (!fs::exists(config) || !fs::exists(backup / "installer.k0")) return "interrupted";
    First package(read_file(backup / "installer.k0", install_limit), release_key());
    if (!fs::exists(chosen)) return "interrupted";
    check(read_text(lnx / "ro") == "1", "LNX protection missing");
    auto boot = running();
    auto status = first_status(package, image, boot.result, boot.release);
    return status + " " + package.version;
}

inline void report_status() {
    string state;
    try {
        state = inspect_boot();
    } catch (const std::exception &) {
        state = "unknown";
    }
    publish(status_file, state + "\n");
    fs::permissions(status_file, fs::perms(0644));
}

inline string initial_layout(const path &lnx) {
    auto app = partition("APP"), uda = partition("UDA");
    root_check(uda);
    check(app.parent_path() == uda.parent_path() && lnx.parent_path() == uda.parent_path(),
          "partitions on different disks");
    Partitions bounds;
    for (auto &[name, node] : std::map<string, path>{{"APP", app}, {"UDA", uda}, {"LNX", lnx}}) {
        auto start = std::stoull(read_text(node / "start"));
        auto count = std::stoull(read_text(node / "size"));
        check(start <= UINT32_MAX && count <= UINT32_MAX, "partition range");
        bounds.emplace(name, Bounds{start, count});
    }
    File media(device(app), O_RDONLY | O_EXCL);
    check(read_text(app / "ro") == "0", "APP read only");
    auto pin = app_pin(app, media, bounds, true);
    if (pin.rfind("app-tail-v1 ", 0) == 0)
        check(zero(media.read(media.size() - (1 << 20), 1 << 20)), "APP tail occupied");
    return pin;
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

inline void write_config(const First &package, const string &pin) {
    auto dir = config.parent_path();
    if (fs::create_directories(dir)) fs::permissions(dir, fs::perms(0755));
    directory(dir);
    check_uda_path(dir);
    auto next = dir / "k0.new";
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

// Run twice under the Manager lock. The offline run cannot reuse a successful
// check from the desktop session. Only it can open LNX for writing.
inline void migrate(const string &bundle, const path &work, bool offline, UpdateIssue &issue) {
    issue = UpdateIssue::integrity;
    First package(bundle, release_key());
    issue = UpdateIssue::boot_layout;
    check(unmanaged() && !fs::exists(proofs), "k0 already present or incomplete");
    auto lnx = partition("LNX");
    check(read_text(lnx / "ro") == "0", "LNX is protected");
    File media(device(lnx), O_EXCL | (offline ? O_RDWR : O_RDONLY));
    issue = UpdateIssue::k0_kernel;
    auto original = read_lnx(media);
    struct utsname name{};
    check(!uname(&name) && read_text("/usr/share/smokemainline/kernel-release") == name.release,
          "unknown kernel release");
    InitialKit working;
    auto image = package.wrap(original, name.release, working);
    issue = UpdateIssue::k0_app;
    auto pin = initial_layout(lnx);
    {
        Device inspect(pin, false);
        empty_app(mountpoint);
        check(fs::space(mountpoint).available >= image.size() + (1 << 20), "insufficient APP space");
        inspect.finish();
    }
    issue = UpdateIssue::k0_modules;
    Tree staged{work / "kernels", "/usr/lib/modules", work / "proofs", check_uda_path};
    check_uda_path(staged.modules);
    stage_first(package, working, staged);
    auto snapshot = hex(digest(original)) + "\n" + pin + "\n" + hex(digest(bundle));
    if (!offline) {
        publish(work.parent_path() / "snapshot", snapshot);
        return;
    }
    issue = UpdateIssue::changed;
    check(read_file(work.parent_path() / "snapshot", 1024) == snapshot, "changed before migration");
    issue = UpdateIssue::k0_backup;
    check_uda_path(backup.parent_path());
    reserve_lnx(backup, original, bundle);
    // From here, an interrupted operation has an explicit recovery record.
    issue = UpdateIssue::k0_interrupted;
    copy_tree(staged.proofs, proofs);
    {
        Device target(pin, true);
        first_app(package, staged, target.tree);
        target.finish();
    }
    {
        Device verify(pin, false);
        check(verify.tree.plan() == package.plan, "APP plan changed");
        verify.tree.verify(package.slot(), package.key, false);
        verify.finish();
    }
    check(initial_layout(lnx) == pin && read_lnx(media) == original, "layout changed");
    write_config(package, pin);
    sync();
    check(read_battery().readiness() == UpdateIssue::none, "power changed");
    // All persistent metadata is durable. LNX is the final write.
    auto written = pwrite(media.fd, image.data(), image.size(), 0);
    int synced = fsync(media.fd);
    // The persistent guard first runs on the next boot. Protect this
    // session as well, even after a short write or a failed flush.
    int ro = 1, actual = 0;
    check(!ioctl(media.fd, BLKROSET, &ro) && !ioctl(media.fd, BLKROGET, &actual) &&
          actual == 1 && read_text(lnx / "ro") == "1", "LNX protection");
    check(written == ssize_t(image.size()) && !synced &&
          media.read(0, image.size()) == image, "LNX installation");
}
} // namespace k0
