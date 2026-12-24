// SPDX-License-Identifier: GPL-2.0-only
#include "stage.hpp"
#include "../k0/store.hpp"
#include "catalog.hpp"
#include "offline.hpp"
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
    check_unfinished(id);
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
        if (id == "mesa" || id == "kernel") unpack(r, dir);
        auto debs = check_install(r, dir);
        // A kernel for k0 goes to new directories. Publish the choice while
        // the verified source kernel is running, then restart once.
        if (id == "manager" || working_kernel(id)) {
            install(r, dir, debs);
            fs::remove_all(dir);
            if (id != "manager") restart();
            return;
        }
        require(save(dir / "latest.json", header) && save(dir / "component", id), "pending metadata");
        schedule(dir);
    } catch (...) {
        fs::remove_all(dir);
        throw;
    }
}
