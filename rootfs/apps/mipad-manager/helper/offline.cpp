// SPDX-License-Identifier: GPL-2.0-only
#include "offline.hpp"
#include "../k0/store.hpp"
#include "catalog.hpp"
#include "packages.hpp"
#include "transition.hpp"
#include "../core/status.hpp"
#include <iostream>

static const fs::path update_link = "/system-update", started = pending / "started",
                      discarded = paths::data / "discarded";

static bool scheduled() {
    return fs::is_symlink(update_link) && fs::read_symlink(update_link) == pending;
}

// The component of an installation that no restart will continue.
static string unfinished() {
    return scheduled() ? string() : line(pending / "component");
}

// A partly deleted directory must never look like an installation.
static void discard() {
    sync();
    fs::remove_all(discarded);
    if (fs::exists(pending)) fs::rename(pending, discarded);
    if (scheduled()) fs::remove(update_link);
    sync();
    fs::remove_all(discarded);
}

void check_unfinished(const string &id) {
    require(!fs::exists(fs::symlink_status(update_link)), "restart pending", UpdateIssue::pending);
    // A new Manager may be what the unfinished installation needs.
    require(id == "manager" || unfinished().empty(), "unfinished installation", UpdateIssue::unfinished);
}

void schedule(const fs::path &dir) {
    sync();
    fs::remove_all(pending); // Without a component, see check_unfinished().
    fs::rename(dir, pending);
    sync();
    fs::create_symlink(pending, update_link);
    restart();
}

void publish_unfinished() {
    fs::remove_all(discarded);
    auto id = unfinished();
    if (id.empty()) {
        fs::remove(paths::unfinished);
        return;
    }
    k0::publish(paths::unfinished, id + "\n");
    fs::permissions(paths::unfinished, fs::perms(0644));
}

void resume() {
    check_unfinished("manager");
    require(!unfinished().empty(), "no unfinished installation", UpdateIssue::changed);
    device_ready();
    k0::publish(started, "resumed\n");
    fs::create_symlink(pending, update_link);
    restart();
}

// k0 comes with its own kernel. Other components can still be finished.
void replace_pending_kernel() {
    if (line(pending / "component") == "kernel") discard();
}

static void install_pending(const Release &r, bool repeated) {
    require(repeated || newer(r), "old release", UpdateIssue::changed);
    if (r.id != "system") {
        // Unpack again, an earlier attempt may have been cut short.
        for (auto &f : fs::directory_iterator(pending))
            if (f.path().extension() == ".deb") fs::remove(f.path());
        for (auto name : {"boot.img", "package", "incoming"}) fs::remove_all(pending / name);
        unpack(r, pending);
    }
    install(r, pending, check_install(r, pending));
}

void offline() {
    if (!scheduled()) return;
    // The link stays until the end, so the next boot repeats an interrupted
    // installation. It does so once, or a hang would lock the user out.
    const bool repeated = fs::exists(started) || !save(started, "started\n");
    if (repeated) fs::remove(update_link);
    sync();
    bool wait = false;
    try {
        string id = line(pending / "component");
        require(id == "kernel" || id == "mesa" || id == "system", "component");
        auto r = verify(line(pending / "latest.json"), id);
        verify_asset(r, pending);
        // A cut while LNX is written needs a computer, so the kernel waits
        // for the battery. Half of Mesa may leave no desktop to finish it
        // from, and packages can always be repeated.
        if (!repeated || id == "kernel") {
            auto issue = resources(read_battery());
            wait = repeated && issue != UpdateIssue::none;
            device_ready(issue);
        }
        install_pending(r, repeated);
        save(paths::result, app_update(r) ? "kernel pending" : id + " OK");
    } catch (const std::exception &e) {
        std::cerr << "Installation failed: " << e.what() << '\n';
        save(paths::result, string("error ") + e.what());
    }
    // After an error the release is offered again. Repeating it from the
    // same files would only repeat the error.
    if (!wait) discard();
    restart();
}
