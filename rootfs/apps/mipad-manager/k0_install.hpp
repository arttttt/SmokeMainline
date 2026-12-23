// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_repair.hpp"
#include "k0_replace.hpp"

namespace k0 {
// One path installs, reinstalls and restores k0. It does not depend on how
// the tablet started. The signed installer and the boot image it belongs to
// are enough to rebuild LNX and APP. Intact kernels stay as long as the
// filesystem can hold them. Otherwise the user confirms formatting APP.
struct InstallSource {
    string bundle, boot;
    path modules;

    // The unpacked kernel package is present only for a restore.
    explicit InstallSource(const path &dir)
        : bundle(read_file(dir / "initial.k0", install_limit)), boot(read_file(dir / "boot.img", 20 << 20)),
          modules(fs::exists(dir / "package") ? dir / "package/usr/lib/modules" : path("/usr/lib/modules")) {}
    string id() const { return hex(digest(digest(bundle) + digest(boot))); }
};

// The modules may be missing or changed. Replace them only then.
inline void place_modules(const Tree &staged, const First &package) {
    auto slot = package.slot();
    Tree live{staged.kernels, "/usr/lib/modules", staged.proofs, check_uda_path};
    if (succeeds([&] { live.verify(slot, package.key, false); })) return;
    check(staged.modules != live.modules, "installed modules");
    auto target = live.modules / slot.release, retired = live.modules / (".retired-" + slot.release);
    fs::remove_all(retired);
    if (fs::exists(fs::symlink_status(target))) fs::rename(target, retired);
    copy_tree(staged.modules / slot.release, target);
    live.verify(slot, package.key, false);
    fs::remove_all(retired);
}

// Move the records of an earlier installation aside. An interruption
// leaves a state that can be restored again.
inline void retire_records() {
    auto data = backup.parent_path(), old = data / "k0-old";
    fs::remove_all(old);
    check(fs::create_directory(old), "previous k0 records");
    for (auto &source : {awaiting, saved_loader, backup, config})
        if (fs::exists(fs::symlink_status(source))) fs::rename(source, old / source.filename());
    fs::create_directories(proofs);
    remove_guard("/etc/systemd/system");
    flush(old);
    flush(data);
}

// The desktop may have mounted APP for browsing.
inline void release_app(const path &app) {
    auto id = read_text(app / "dev");
    std::ifstream mounts("/proc/self/mountinfo");
    std::vector<string> points;
    string row;
    while (std::getline(mounts, row)) {
        std::istringstream fields(row);
        string number, parent, dev, root, point;
        if (fields >> number >> parent >> dev >> root >> point && dev == id) points.push_back(point);
    }
    for (auto it = points.rbegin(); it != points.rend(); ++it) umount(it->c_str());
}

// APP can keep its kernels if the filesystem is sound and has room for
// the emergency kernel.
inline bool usable_app(const path &app, uint64_t bytes) {
    return succeeds([&] {
        {
            File media(device(app), O_RDONLY | O_EXCL);
            auto sb = media.read(1024, 512);
            sb[58] = 1; // e2fsck decides about an unclean unmount.
            sb[59] = 0;
            check(usable_superblock(sb, bytes), "APP superblock");
        }
        check(!fs_tool({"/usr/sbin/e2fsck", "-fn", device(app)}), "APP filesystem");
        fs::create_directory(mountpoint);
        directory(mountpoint);
        check(!mount(device(app).c_str(), mountpoint.c_str(), "ext4",
                     MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC | MS_NOATIME, "noload"), "mount APP");
        std::error_code ec;
        bool ours = fs::is_directory(fs::symlink_status(mountpoint / "kernels", ec));
        bool room = fs::space(mountpoint, ec).available >= app_free;
        check(!umount(mountpoint.c_str()), "unmount APP");
        check(ours && room, "no k0 kernels or no space");
    });
}

inline string app_mark(const path &app, uint64_t bytes) {
    File media(device(app), O_RDONLY | O_EXCL);
    check_node(app, media);
    check_app_size(media, bytes);
    return hex(digest(media.read(1024, 512) + media.read(bytes - app_reserve, app_reserve)));
}

inline string pin_app(const path &app, uint64_t bytes, bool format) {
    File media(device(app), O_RDWR | O_EXCL);
    check_node(app, media);
    if (format) format_app(media, bytes);
    else clear_attempts(media, bytes);
    return app_pin(app, media);
}

// Returns the identity of the finished filesystem.
inline string prepare_app(const path &app, uint64_t bytes, const Tree &staged, const First &package, bool erase) {
    fs_tool({"/usr/sbin/e2fsck", "-fy", device(app)});
    string pin;
    if (usable_app(app, bytes) && succeeds([&] {
            pin = pin_app(app, bytes, false);
            Device target(pin, true);
            mend_app(target.tree, staged, package);
            target.finish();
        })) return pin;
    check(erase, "APP cannot be repaired");
    pin = pin_app(app, bytes, true);
    fs::remove_all(proofs);
    fs::remove(backup.parent_path() / "kernel.sequence");
    copy_tree(staged.proofs, proofs);
    Device target(pin, true);
    first_app(package, staged, target.tree);
    target.finish();
    return pin;
}

inline void install_loader(const path &dir, const path &work, bool apply, UpdateIssue &issue, string consent = {}) {
    issue = UpdateIssue::integrity;
    InstallSource source(dir);
    First package(source.bundle, release_key());
    check(package.report_v2() && matches(source.boot, package.source), "installer and kernel do not match");
    check_update_links();
    auto lnx = partition("LNX"), app = partition("APP");
    if (!apply) release_app(app);
    issue = UpdateIssue::changed;
    auto state = inspect_boot();
    check(state.rfind("restore ", 0) == 0 || state.rfind("plain ", 0) == 0 || state.rfind("error ", 0) == 0,
          "k0 needs no installation");
    issue = UpdateIssue::k0_kernel;
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto current = read_lnx(media), original = replaced_partition(current, source.boot);
    InitialKit working;
    auto image = package.wrap(original, package.slot().release, working);
    issue = UpdateIssue::k0_modules;
    Tree staged{work / "kernels", source.modules, work / "proofs", check_uda_path};
    check_uda_path(staged.modules);
    stage_first(package, working, staged);
    issue = UpdateIssue::k0_layout;
    auto layout = app_layout(lnx, media);

    issue = UpdateIssue::busy;
    auto mark = app_mark(app, layout.bytes);
    bool keep = usable_app(app, layout.bytes);
    auto snapshot = source.id() + layout.identity + hex(digest(current)) + mark;
    auto token = keep ? string() : erase_token(layout.identity, mark, source.id());
    if (!apply) {
        if (consent.empty() && !token.empty()) {
            issue = UpdateIssue::k0_erase;
            std::cout << token << std::flush;
            check(false, "APP needs confirmation");
        }
        issue = UpdateIssue::changed;
        check(consent == token, "APP confirmation expired");
        publish(dir / "snapshot", snapshot);
        publish(dir / "consent", consent);
        return;
    }
    issue = UpdateIssue::changed;
    check(read_file(dir / "snapshot", 1024) == snapshot && read_file(dir / "consent", 128) == token,
          "changed before installation");
    issue = read_battery().readiness();
    check(issue == UpdateIssue::none, "power changed");

    issue = UpdateIssue::k0_modules;
    place_modules(staged, package);
    issue = UpdateIssue::k0_backup;
    // Save the standalone kernel for recovery. LNX itself may be damaged.
    reserve_lnx(work / "reserve", original, source.bundle);
    retire_records();
    fs::rename(work / "reserve", backup);
    flush(backup.parent_path());
    issue = UpdateIssue::k0_app;
    auto pin = prepare_app(app, layout.bytes, staged, package, !keep);
    string plan;
    {
        Device verify(pin, false);
        plan = verify.tree.plan();
        check(!validate_plan(plan, package.key), "APP plan");
        verify.tree.verify(Slot(View(plan).substr(128, 192)), package.key, false);
        verify.finish();
    }
    write_config(package, pin);
    sync();
    issue = UpdateIssue::changed;
    check(app_identity(lnx, media) == layout.identity && read_lnx(media) == current, "LNX changed");
    issue = read_battery().readiness();
    check(issue == UpdateIssue::none, "power changed");
    issue = UpdateIssue::k0_backup;
    expect_boot(false, replaced_partition(current, image), layout.identity, pin, plan);
    // All other files are durable. LNX is the final write.
    issue = UpdateIssue::k0_write;
    write_loader(lnx, media, current, image);
}
} // namespace k0
