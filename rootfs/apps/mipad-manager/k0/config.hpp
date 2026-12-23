// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "device.hpp"
#include "first.hpp"

// The persistent description of a public installation in /etc.
namespace k0 {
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
    republish(unit, read_file(files / unit.filename(), 4096));
    republish(dropin, "[Unit]\nRequires=smoke-protect-lnx.service\nAfter=smoke-protect-lnx.service\n");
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
