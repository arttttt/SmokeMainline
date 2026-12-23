// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "state.hpp"

namespace k0 {
// Keep one independently verifiable recovery copy on UDA. Before a second
// replacement the previous evidence stays live until the exchange is durable.
inline void save_previous(const path &pending, View bytes, View original, View target, const Installed &boot) {
    check_uda_path(pending);
    auto next = pending / "previous";
    check(fs::create_directory(next), "unfinished loader backup");
    publish(next / "before.sha256", hex(digest(original)));
    auto expected = hex(digest(replaced_partition(original, target)));
    publish(next / "after.sha256", expected);
    if (!boot.proof.empty()) publish(next / "prior.k0", boot.proof);
    original = original.substr(0, original_size(original));
    publish(next / "LNX.img", original);
    publish(next / "LNX.sha256", hex(digest(original)) + "  LNX.img\n");
    publish(next / "update.k0", bytes);
    publish(next / "identity", boot.identity + "\n" + boot.pin);
    flush(next);
    if (fs::exists(saved_loader)) {
        directory(saved_loader);
        check_uda_path(saved_loader);
        check(!renameat2(AT_FDCWD, next.c_str(), AT_FDCWD, saved_loader.c_str(), RENAME_EXCHANGE),
              "loader backup exchange");
    } else fs::rename(next, saved_loader);
    flush(saved_loader.parent_path());
    flush(pending);
    check(read_file(saved_loader / "after.sha256", 64) == expected &&
          (boot.proof.empty() || read_file(saved_loader / "prior.k0", install_limit) == boot.proof) &&
          read_file(saved_loader / "LNX.img", original.size()) == original &&
          read_file(saved_loader / "identity", 512) == boot.identity + "\n" + boot.pin &&
          read_file(saved_loader / "LNX.sha256", 128) == hex(digest(original)) + "  LNX.img\n" &&
          read_file(saved_loader / "update.k0", install_limit) == bytes, "loader backup readback");
}

// LNX is normally read-only. Retain the exclusive descriptor even while
// opening the second, writable descriptor. Restore protection on all exits.
inline void write_loader(const path &lnx, const File &media, View previous, View image) {
    int ro = 0;
    check(!ioctl(media.fd, BLKROSET, &ro), "unlock LNX");
    auto protect = [&] {
        int wanted = 1, actual = 0;
        check(!ioctl(media.fd, BLKROSET, &wanted) && !ioctl(media.fd, BLKROGET, &actual) &&
              actual == 1 && read_text(lnx / "ro") == "1", "restore LNX protection");
    };
    try {
        File writer(device(lnx), O_RDWR);
        check_node(lnx, writer);
        check(read_lnx(writer) == previous, "LNX changed before write");
        auto written = pwrite(writer.fd, image.data(), image.size(), 0);
        auto synced = fsync(writer.fd);
        check(written == ssize_t(image.size()) && !synced, "loader write");
    } catch (...) {
        protect();
        throw;
    }
    protect();
    check(!ioctl(media.fd, BLKFLSBUF) &&
          read_lnx(media) == replaced_partition(previous, image), "loader readback");
}

inline string replace_loader(View bytes, const path &dir, bool offline, UpdateIssue &issue) {
    issue = UpdateIssue::integrity;
    auto trusted = release_key();
    issue = UpdateIssue::k0_layout;
    auto lnx = partition("LNX");
    File media(device(lnx), O_RDONLY | O_EXCL);
    auto original = read_lnx(media);
    issue = UpdateIssue::k0_incompatible;
    auto boot = installed_loader(lnx, media, original);
    check((boot.state == "working" || boot.state == "development") &&
          !fs::exists("/run/smoke/k0-trial"), "incompatible loader");
    string image;
    if (Loader::accepts(bytes)) {
        Loader change(bytes, trusted);
        check(!boot.dev && boot.version != change.version && boot.key == change.key,
              "incompatible public loader");
        auto first = Installation::read(read_file(backup / "installer.k0", install_limit), trusted, original);
        image = change.compose(first, original);
    } else {
        Replacement change(bytes, trusted);
        check((boot.version == "-" || boot.version == change.from) &&
              (boot.fallback.empty() || boot.fallback == change.fallback), "wrong loader version");
        image = change.replace(original, boot.key, boot.dev);
    }
    auto target = hex(digest(image));
    auto snapshot = hex(digest(bytes)) + hex(digest(original)) + boot.identity +
                    hex(digest(boot.pin)) + hex(digest(boot.plan));
    if (!offline) {
        publish(dir / "snapshot", snapshot);
        return target;
    }
    issue = UpdateIssue::changed;
    check(read_file(dir / "snapshot", snapshot.size()) == snapshot, "loader update changed");
    issue = UpdateIssue::k0_backup;
    save_previous(dir, bytes, original, image, boot);
    issue = UpdateIssue::changed;
    auto app = partition("APP");
    {
        Device inspect(boot.pin, false);
        check(inspect.tree.plan() == boot.plan && manual_layout(inspect, boot.pin),
              "loader plan or attempts changed");
        inspect.finish();
    }
    File guard(device(app), O_RDONLY | O_EXCL);
    check_node(app, guard);
    check(app_pin(app, guard, {}, true) == boot.pin && app_identity(lnx, media) == boot.identity &&
          read_text(lnx / "ro") == "1" && read_lnx(media) == original, "loader media changed");
    issue = read_battery().readiness();
    check(issue == UpdateIssue::none, "power changed");
    issue = UpdateIssue::k0_backup;
    expect_boot(true, replaced_partition(original, image), boot.identity, boot.pin, boot.plan);
    issue = UpdateIssue::k0_write;
    write_loader(lnx, media, original, image);
    return target;
}
} // namespace k0
