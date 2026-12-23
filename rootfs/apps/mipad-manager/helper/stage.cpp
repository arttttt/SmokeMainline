// SPDX-License-Identifier: GPL-2.0-only
#include "stage.hpp"
#include "../k0/store.hpp"
#include "catalog.hpp"
#include "packages.hpp"
#include "transition.hpp"
#include "../core/status.hpp"
#include <cstring>
#include <iostream>

static void receive(const Release &r, const fs::path &dir) {
    char block[65536];
    for (const auto &part : r.files) {
        std::ofstream out(dir / part.filename, std::ios::binary);
        for (long left = part.size; left > 0;) {
            auto n = fread(block, 1, std::min<long>(left, sizeof(block)), stdin);
            require(n > 0, "interrupted download");
            out.write(block, n);
            left -= n;
        }
        out.close();
        require(!out.fail(), "payload");
    }
    if (!app_update(r)) return;
    auto payload = read_transition(stdin, r);
    validate_transition(r, payload);
    k0::publish(dir / "transition.bin", payload);
}

void stage(const string &id) {
    device_ready();
    require(!fs::exists(pending), "pending installation", UpdateIssue::pending);
    char header[8192];
    require(fgets(header, sizeof(header), stdin) && strchr(header, '\n'), "manifest");
    auto r = verify(header, id);
    require(newer(r), "old release", UpdateIssue::changed);
    auto dir = paths::data / "download";
    fs::remove_all(dir);
    fs::create_directory(dir);
    try {
        receive(r, dir);
        require(fgetc(stdin) == EOF && !ferror(stdin), "unexpected payload");
        verify_asset(r, dir);
        if (id == "manager") {
            install(r, dir);
            fs::remove_all(dir);
            return;
        }
        if (id != "system") unpack(r, dir);
        if (working_kernel(id)) {
            // All files go to new directories. Publish the choice while
            // the verified source kernel is running, then restart once.
            install(r, dir);
            fs::remove_all(dir);
            restart();
            return;
        }
        inspect(r, dir);
        if (id == "kernel" && !app_update(r)) boot_partition(dir / "boot.img");
        require(save(dir / "latest.json", header) && save(dir / "component", id), "pending metadata");
        fs::rename(dir, pending);
        sync();
        fs::create_symlink(pending, "/system-update");
        restart();
    } catch (...) {
        fs::remove_all(dir);
        throw;
    }
}

void offline() {
    if (!fs::is_symlink("/system-update") || fs::read_symlink("/system-update") != pending) return;
    fs::remove("/system-update");
    sync();
    auto component = line(pending / "component");
    try {
        string id = component;
        require(id == "kernel" || id == "mesa" || id == "system", "component");
        auto r = verify(line(pending / "latest.json"), id);
        device_ready();
        require(newer(r), "old release", UpdateIssue::changed);
        verify_asset(r, pending);
        if (id != "system") {
            for (auto &f : fs::directory_iterator(pending))
                if (f.path().extension() == ".deb" || f.path().filename() == "boot.img")
                    fs::remove(f.path());
            unpack(r, pending);
        }
        install(r, pending);
        save(paths::result, app_update(r) ? "kernel pending" : id + " OK");
    } catch (const std::exception &e) {
        std::cerr << "Installation failed: " << e.what() << '\n';
        save(paths::result, string("error ") + e.what());
    }
    fs::remove_all(pending);
    restart();
}
