// SPDX-License-Identifier: GPL-2.0-only
// Fault injection only in the file-backed test process. Stop before or
// after each real sync, including directory and attempt-sector writes.
#include <unistd.h>
#include <cerrno>
namespace k0 {
static int stop, point;
static bool full;
static int fsync(int fd) {
    if (++point == stop) {
        if (!full) _exit(80);
        errno = ENOSPC;
        return -1;
    }
    int rc = ::fsync(fd);
    if (++point == stop) _exit(80);
    return rc;
}
}
#include "k0_model.hpp"
#include "k0_payload.hpp"
#include "k0_inventory.hpp"
#include <iostream>

struct Copy : k0::Copy {
    using k0::Copy::Copy;
    unsigned step = 0, cut = 0;
    k0::Pair write_sector(unsigned i, k0::View bytes, const k0::Pair *expected = nullptr) {
        auto state = k0::Copy::write_sector(i, bytes, expected);
        if (++step == cut) throw std::runtime_error("power loss");
        return state;
    }
    void plan(k0::View bytes) {
        k0::Copy::plan(bytes);
        if (++step == cut) throw std::runtime_error("power loss");
    }
};

int main(int argc, char **args) try {
    if (argc != 8) return 2;
    Copy store(args[1]);
    auto key = k0::read_file(args[2], 32);
    k0::Running boot{k0::read_file(args[3], k0::report_size), args[4], k0::View(args[5]) == "dev"};
    if (auto stop = std::getenv("SMOKE_TEST_SYNC")) {
        k0::stop = std::stoi(stop);
        k0::full = k0::stop < 0;
        if (k0::full) k0::stop = -k0::stop;
    }
    if (k0::View(args[6]) == "confirm") {
        int calls = 0;
        auto seq = k0::confirm(store, key, boot, [&] {
            return ++calls <= std::stoi(args[7]);
        });
        std::cout << seq << '\n';
    } else if (k0::View(args[6]) == "working") {
        auto tree = k0::staged(args[7]);
        auto embedded = k0::read_file(std::filesystem::path(args[1]) / "embedded.sha256", 32);
        k0::install_working(store, tree, key, boot, embedded, boot.dev);
    } else if (k0::View(args[6]) == "payload" || k0::View(args[6]) == "working-payload") {
        namespace fs = std::filesystem;
        fs::path source = args[7];
        auto payload = k0::read_file(source / "transition.bin", k0::transition_size);
        auto zip = k0::read_file(source / "kernel.zip", 1 << 20);
        bool working = k0::View(args[6]) == "working-payload";
        if (working)
            k0::check_working_payload(payload, key, "kernel-2026.12.16.2", "7.3.9-smoke-2",
                                      2, k0::hex(k0::digest(zip)));
        else k0::check_payload(payload, key, boot, "7.3.9-smoke-2", 2, k0::hex(k0::digest(zip)));
        auto incoming = k0::prepare(source / "trial", payload, key, [&](auto, auto dest) {
            fs::copy(source / "UDA", dest, fs::copy_options::recursive);
        });
        if (working) {
            auto embedded = k0::read_file(fs::path(args[1]) / "embedded.sha256", 32);
            k0::install_working(store, incoming, key, boot, embedded);
        } else k0::install_trial(store, incoming, key, boot);
    } else {
        store.cut = std::stoi(args[7]);
        k0::install_trial(store, k0::staged(args[6]), key, boot);
    }
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
