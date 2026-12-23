// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "device.hpp"
#include "first.hpp"
#include "../core/battery.hpp"
#include <algorithm>
#include <linux/loop.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>

namespace k0 {
static_assert(sizeof(off_t) >= 8, "APP needs large file offsets");

inline void check_node(const path &node, const File &file) {
    struct stat st{};
    check(!fstat(file.fd, &st) && S_ISBLK(st.st_mode) &&
          read_text(node / "dev") == std::to_string(major(st.st_rdev)) + ":" +
                                      std::to_string(minor(st.st_rdev)) &&
          file.size() / 512 == std::stoull(read_text(node / "size")), "wrong partition node");
}

// Check topology independently of ext4. An invalid filesystem must never
// turn a failed device or partition lookup into an offer to erase it.
struct AppLayout {
    string identity;
    uint64_t bytes;
};

inline AppLayout app_layout(const path &lnx, const File &boot) {
    auto app = partition("APP"), uda = partition("UDA"), disk = app.parent_path();
    root_check(uda);
    check_node(lnx, boot);
    check(disk == uda.parent_path() && disk == lnx.parent_path() &&
          read_text(app / "ro") == "0", "inconsistent eMMC");
    Partitions bounds;
    for (auto &[name, node] : std::map<string, path>{{"APP", app}, {"UDA", uda}, {"LNX", lnx}}) {
        auto start = std::stoull(read_text(node / "start"));
        auto count = std::stoull(read_text(node / "size"));
        check(start <= UINT32_MAX && count <= UINT32_MAX, "partition range");
        bounds.emplace(name, Bounds{start, count});
    }
    File media(device(disk), O_RDONLY);
    check_node(disk, media);
    auto size = media.size();
    auto head = media.read(0, 34 * 512), tail = media.read(size - 33 * 512, 33 * 512);
    check_gpt(head, tail, size / 512, bounds);
    check(mocha_layout(bounds, size / 512), "unknown Mocha partition layout");
    return {hex(digest(read_text(disk / "device/cid") + std::to_string(size) + head + tail)),
            uint64_t(bounds.at("APP").second) * 512};
}

inline string app_identity(const path &lnx, const File &boot) {
    return app_layout(lnx, boot).identity;
}

inline void check_app_size(const File &file, uint64_t size) {
    struct stat st{};
    check(!fstat(file.fd, &st) && size > app_reserve && !(size % 4096) &&
          (S_ISBLK(st.st_mode) ? file.size() == size :
           S_ISREG(st.st_mode) && st.st_size >= 0 && uint64_t(st.st_size) == size), "APP size");
}

inline int fs_tool(std::vector<string> args) {
    std::vector<char *> argv;
    for (auto &arg : args) argv.push_back(arg.data());
    argv.push_back(nullptr);
    auto pid = fork();
    check(pid >= 0, "cannot start filesystem utility");
    if (!pid) {
        int fd = open("/dev/null", O_RDWR);
        if (fd < 0 || dup2(fd, 0) < 0 || dup2(fd, 1) < 0) _exit(127);
        execv(argv[0], argv.data());
        _exit(127);
    }
    int status;
    check(waitpid(pid, &status, 0) == pid && WIFEXITED(status), "filesystem utility failed");
    return WEXITSTATUS(status);
}

// Keep the mapping open until the tools have exited. Only its backing
// descriptor selects the target. For a fresh APP the attempt area is
// outside the mapping, even if a tool tries to use the whole device.
struct AppLoop {
    path node;
    File loop;
    static path unused() {
        File control("/dev/loop-control", O_RDWR);
        int index = ioctl(control.fd, LOOP_CTL_GET_FREE);
        check(index >= 0, "no free loop device");
        return "/dev/loop" + std::to_string(index);
    }
    AppLoop(const File &src, uint64_t bytes, bool writable) : node(unused()), loop(node, O_RDWR) {
        struct loop_config cfg{};
        cfg.fd = src.fd;
        cfg.info.lo_sizelimit = bytes;
        cfg.info.lo_flags = LO_FLAGS_AUTOCLEAR | (writable ? 0 : LO_FLAGS_READ_ONLY);
        check(!ioctl(loop.fd, LOOP_CONFIGURE, &cfg) && loop.size() == bytes, "APP loop geometry");
    }
};

inline void make_ext4(const path &node, uint64_t bytes) {
    check(bytes >= app_free && !(bytes % 4096), "APP filesystem size");
    check(!fs_tool({"/usr/sbin/mke2fs", "-q", "-F", "-t", "ext4", "-b", "4096", "-I", "256",
                    "-L", "SMOKE_APP", "-O", "none,extent,filetype,sparse_super,large_file,dir_index,ext_attr",
                    "-E", "nodiscard,lazy_itable_init=0", node, std::to_string(bytes / 4096)}),
          "APP format");
}

inline void clear_attempts(const File &target, uint64_t bytes) {
    const auto start = bytes - app_reserve;
    string blank(app_reserve, 0);
    if (target.read(start, app_reserve) == blank) return;
    check(pwrite(target.fd, blank.data(), blank.size(), start) == ssize_t(blank.size()) &&
          !fsync(target.fd) && target.read(start, app_reserve) == blank, "attempt records");
}

// Called only after explicit erase approval.
inline void format_app(const File &target, uint64_t bytes) {
    check_app_size(target, bytes);
    const auto length = bytes - app_reserve;
    {
        AppLoop mapping(target, length, true);
        make_ext4(mapping.node, length);
        check(!fsync(mapping.loop.fd) && !fs_tool({"/usr/sbin/e2fsck", "-fn", mapping.node}),
              "APP consistency");
    }
    clear_attempts(target, bytes);
    check(!fsync(target.fd) && usable_superblock(target.read(1024, 512), bytes), "APP format readback");
}

} // namespace k0
