// SPDX-License-Identifier: GPL-2.0-only
#include "loader.hpp"
#include "../k0/install.hpp"
#include "packages.hpp"
#include "transition.hpp"
#include <gio/gio.h>
#include <gio/gunixfdlist.h>
#include <sys/file.h>
#include <iostream>

void install_loader(const fs::path &dir, bool apply, const string &consent) {
    auto issue = UpdateIssue::integrity;
    try {
        k0::install_loader(dir, dir / (apply ? "work" : "preview"), apply, issue, consent);
    } catch (const std::exception &e) {
        throw Failure(issue, e.what());
    }
}

static string replace_loader_checked(const string &bytes, const fs::path &dir, bool offline) {
    auto issue = UpdateIssue::integrity;
    try {
        return k0::replace_loader(bytes, dir, offline, issue);
    } catch (const std::exception &e) {
        throw Failure(issue, e.what());
    }
}

// A transient system service owns the write even if GNOME exits. It
// consumes a one-use request from the current boot under the Manager lock.
static void start_loader(const fs::path &dir, int lock) {
    auto ticket = k0::read_text("/proc/sys/kernel/random/uuid");
    k0::publish(dir / "request", k0::boot_id() + ticket);
    require(!flock(lock, LOCK_UN), "loader handoff");
    execl("/usr/bin/systemd-run", "systemd-run", "--quiet", "--wait", "--collect",
        "--unit=mipad-loader", "--property=PrivateMounts=yes", "--property=TimeoutStopSec=infinity",
        "--property=ExecStopPost=/usr/libexec/mipad-update protect-k0",
        paths::helper, "apply-k0", ticket.c_str(), nullptr);
    throw Failure(UpdateIssue::package, "cannot start loader service");
}

// Lay out the files of one installation. The signed manifest binds the
// kernel release and the APP key in the loader binds its boot records.
void unpack_loader(const string &bytes, const fs::path &dir) {
    k0::View input(bytes);
    auto take = [&](size_t size) {
        require(size <= input.size(), "k0 installation size");
        auto part = input.substr(0, size);
        input.remove_prefix(size);
        return part;
    };
    auto file = take(k0::Loader::length(input));
    k0::Loader loader(file, k0::release_key());
    auto end = input.find('\n');
    require(end != k0::View::npos, "kernel manifest");
    auto release = verify(string(take(end)), "kernel");
    take(1);
    auto records = take(k0::working_size);
    check_records(release, records, loader.key);
    k0::publish(dir / "loader.k0", file);
    k0::publish(dir / records_name, records);
    k0::publish(dir / component("kernel").asset, input);
    verify_asset(release, dir);
    unpack(release, dir);
    command({"/usr/bin/dpkg-deb", "--extract", dir / "smokemainline-kernel.deb", dir / "package"});
}

void stage_loader(const string &consent, int lock) {
    device_ready();
    const size_t limit = k0::install_limit + 8192 + k0::working_size + max_asset;
    string bytes, block(1 << 20, 0);
    while (auto n = fread(block.data(), 1, block.size(), stdin)) {
        require(bytes.size() + n <= limit, "k0 file size");
        bytes.append(block, 0, n);
    }
    require(feof(stdin) && !ferror(stdin), "k0 file");
    // Without its link an unfinished offline update can never start.
    fs::remove_all(pending);
    auto dir = paths::data / "download";
    fs::remove_all(dir);
    fs::create_directory(dir);
    try {
        if (k0::is_update(bytes)) {
            require(consent.empty() && !fs::exists(fs::symlink_status(k0::awaiting)),
                    "loader boot pending", UpdateIssue::pending);
            replace_loader_checked(bytes, dir, false);
            k0::publish(dir / "update.k0", bytes);
            k0::publish(dir / "component", "k0-update");
        } else {
            unpack_loader(bytes, dir);
            install_loader(dir, false, consent);
            fs::remove_all(dir / "preview");
            k0::publish(dir / "component", "k0");
        }
        start_loader(dir, lock);
    } catch (...) {
        fs::remove_all(dir);
        k0::report_status();
        throw;
    }
}

static GUnixFDList *inhibit_loader() {
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SYSTEM, nullptr, nullptr);
    require(bus, "system bus", UpdateIssue::busy);
    g_autoptr(GUnixFDList) locks = nullptr;
    g_autoptr(GVariant) result = g_dbus_connection_call_with_unix_fd_list_sync(
        bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
        "Inhibit", g_variant_new("(ssss)", "sleep:shutdown", "mipad-manager", "k0", "block"),
        G_VARIANT_TYPE("(h)"), G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, &locks, nullptr, nullptr);
    require(result && locks && g_unix_fd_list_get_length(locks) == 1, "logind inhibitor", UpdateIssue::busy);
    for (auto property : {"PreparingForShutdown", "PreparingForSleep"}) {
        g_autoptr(GVariant) value = g_dbus_connection_call_sync(
            bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.DBus.Properties",
            "Get", g_variant_new("(ss)", "org.freedesktop.login1.Manager", property),
            G_VARIANT_TYPE("(v)"), G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, nullptr);
        require(value, "logind state", UpdateIssue::busy);
        g_autoptr(GVariant) flag = nullptr;
        g_variant_get(value, "(v)", &flag);
        require(g_variant_is_of_type(flag, G_VARIANT_TYPE_BOOLEAN) && !g_variant_get_boolean(flag),
                "sleep or shutdown in progress", UpdateIssue::busy);
    }
    return g_steal_pointer(&locks);
}

static void lock_packages(const k0::File &file) {
    struct flock lock{};
    lock.l_type = F_WRLCK;
    lock.l_whence = SEEK_SET;
    require(!fcntl(file.fd, F_OFD_SETLK, &lock), "package installation active", UpdateIssue::busy);
}

static void apply_loader(const fs::path &dir, const string &component) {
    device_ready();
    if (component == "k0-update") {
        auto file = k0::read_file(dir / "update.k0", k0::install_limit);
        auto target = replace_loader_checked(file, dir, true);
        save(paths::result, "k0-update written " + target);
    } else {
        require(component == "k0", "loader component");
        install_loader(dir, true);
        save(paths::result, "k0 installed");
    }
}

static void reboot_loader(bool recovery) {
    sync();
    k0::check_update_links();
    // systemctl --check-inhibitors=yes also refuses the GNOME session
    // which requested this installation. Ask logind for a hardware reboot
    // with SD_LOGIND_ROOT_CHECK_INHIBITORS and no kexec or soft reboot.
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SYSTEM, nullptr, nullptr);
    require(bus, "system bus", UpdateIssue::reboot);
    auto call = [&](const char *method, GVariant *args) {
        g_autoptr(GVariant) result = g_dbus_connection_call_sync(
            bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
            method, args, G_VARIANT_TYPE_UNIT, G_DBUS_CALL_FLAGS_NONE, 15000, nullptr, nullptr);
        require(result, method, UpdateIssue::reboot);
    };
    if (recovery) call("SetRebootParameter", g_variant_new("(s)", "recovery"));
    call("RebootWithFlags", g_variant_new("(t)", guint64(1)));
}

void live_loader(const string &ticket) {
    auto dir = paths::data / "download";
    k0::check_uda_path(dir);
    require(ticket.size() == 36 && k0::read_file(dir / "request", 72) == k0::boot_id() + ticket &&
            !fs::exists(fs::symlink_status(pending)), "stale loader request", UpdateIssue::changed);
    require(fs::remove(dir / "request"), "loader request consumed");
    struct Cleanup {
        fs::path path;
        ~Cleanup() {
            std::error_code ec;
            fs::remove_all(path, ec);
        }
    } cleanup{dir};
    auto component = line(dir / "component");
    g_autoptr(GUnixFDList) inhibitor = inhibit_loader();
    k0::File frontend("/var/lib/dpkg/lock-frontend", O_RDWR);
    lock_packages(frontend);
    k0::File database("/var/lib/dpkg/lock", O_RDWR);
    lock_packages(database);
    try {
        apply_loader(dir, component);
    } catch (const Failure &e) {
        save(paths::result, component + " error " + std::to_string(int(e.issue)));
        k0::report_status();
        if (e.issue == UpdateIssue::k0_write) {
            g_clear_object(&inhibitor);
            reboot_loader(true);
        }
        throw;
    }
    k0::report_status();
    g_clear_object(&inhibitor);
    reboot_loader(false);
}

// ExecStopPost also runs if the writer dies while LNX is unlocked.
void protect_loader() {
    if (!fs::exists(k0::awaiting)) return;
    auto lnx = k0::partition("LNX");
    if (k0::read_text(lnx / "ro") == "1") return;
    k0::File media(k0::device(lnx), O_RDONLY | O_EXCL);
    k0::check_node(lnx, media);
    int ro = 1;
    require(!ioctl(media.fd, BLKROSET, &ro) && k0::read_text(lnx / "ro") == "1",
            "restore LNX protection", UpdateIssue::k0_write);
}
