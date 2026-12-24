// SPDX-License-Identifier: GPL-2.0-only
// Runs the real installer against the disposable system made by run.sh.
// CUT=n stops the process after sync n, like a loss of power.
#include <sys/utsname.h>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <unistd.h>
namespace k0 {
static int points;
static int fsync(int fd) {
    int rc = ::fsync(fd);
    auto cut = std::getenv("CUT");
    if (++points == (cut ? std::atoi(cut) : 0)) _exit(80);
    return rc;
}
}
#define main manager_main
#include "helper/common.cpp"
#include "helper/release.cpp"
#include "helper/download.cpp"
#include "helper/transition.cpp"
#include "helper/loader_release.cpp"
#include "helper/catalog.cpp"
#include "helper/packages.cpp"
#include "helper/offline.cpp"
#include "helper/stage.cpp"
#include "helper/loader.cpp"
#include "helper/main.cpp"
#undef main

extern "C" int uname(struct utsname *name) noexcept {
    memset(name, 0, sizeof *name);
    strncpy(name->release, std::getenv("RELEASE"), sizeof name->release - 1);
    return 0;
}

// What k0 would report after starting the selected or emergency kernel.
static string report(bool embedded) {
    using namespace k0;
    string plan, kit, bytes("K0BR\2\1\1\0", 8);
    {
        Device store(read_text(config / "layout"), false);
        plan = store.tree.plan();
        kit = read_file(store.tree.kernels / Slot(View(plan).substr(128, 192)).folder / "kit.bin", 512);
        store.finish();
    }
    if (embedded) {
        auto first = Installation::read(read_file(backup / "installer.k0", install_limit), release_key(), {});
        bytes.replace(5, 3, "\2\0\2", 3);
        bytes += string(8, 0) + first.kit.substr(344, 32);
        bytes.resize(128);
    } else {
        string gen = plan.substr(8, 8);
        std::reverse(gen.begin(), gen.end());
        bytes += gen + digest(kit) + digest(plan);
        bytes.resize(83);
        bytes += '\1';
        bytes.resize(88);
        bytes += digest(kit);
        bytes.resize(128);
    }
    return bytes + string("\1\3APP", 5) + string(43, 0);
}

int main(int argc, char **args) try {
    umask(0077);
    string mode = argc > 1 ? args[1] : "";
    auto dir = paths::data / "download";
    if (mode == "status") {
        k0::report_status();
        std::cout << line(paths::k0_status) << '\n';
    } else if (mode == "report") {
        std::ofstream(k0::chosen, std::ios::binary) << report(string(args[2]) == "embedded");
    } else if (mode == "preview") {
        fs::remove_all(dir);
        fs::create_directories(dir);
        unpack_loader(k0::read_file(args[2], 64 << 20), dir);
        install_loader(dir, false, argc > 3 ? args[3] : "");
        fs::remove_all(dir / "preview");
    } else if (mode == "apply") {
        install_loader(dir, true);
        std::cout << "syncs " << k0::points << '\n';
    } else return 2;
    return 0;
} catch (const Failure &e) {
    std::cerr << e.what() << '\n';
    return int(e.issue);
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
