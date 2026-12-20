// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_store.hpp"
#include "k0_gpt.hpp"
#include <linux/fs.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/utsname.h>

namespace k0 {
inline const path config = "/etc/smokemainline/k0";
inline const path chosen = "/sys/firmware/devicetree/base/chosen/k0,boot-result";
inline const path proofs = "/var/lib/mipad-manager/k0-modules";
inline const path mountpoint = "/run/smoke/k0-app";

inline string read_text(const path &file) {
    std::ifstream input(file);
    string text;
    check(bool(std::getline(input, text)), "missing k0 property");
    return text;
}

inline Running running() {
    struct utsname name{};
    auto profile = read_text(config / "profile");
    check(!uname(&name) && (profile == "public" || profile == "dev"), "k0 profile");
    return {read_file(chosen, 128), name.release, profile == "dev"};
}

inline path partition(const string &name) {
    path found;
    for (const auto &node : fs::directory_iterator("/sys/class/block")) {
        if (node.path().filename().string().find("mmcblk") != 0 ||
            !fs::exists(node.path() / "partition") || read_text(node.path() / "../device/type") != "MMC")
            continue;
        std::ifstream in(node.path() / "uevent");
        string property;
        while (std::getline(in, property)) {
            if (property != "PARTNAME=" + name) continue;
            check(found.empty(), "ambiguous eMMC partition");
            found = fs::canonical(node.path());
        }
    }
    check(!found.empty(), "missing eMMC partition");
    return found;
}

inline path device(const path &node) { return path("/dev") / node.filename(); }

inline void root_check(const path &uda) {
    struct stat root{}, block{};
    struct statvfs stats{};
    check(!stat("/", &root) && !stat(device(uda).c_str(), &block) && S_ISBLK(block.st_mode) &&
          root.st_dev == block.st_rdev && !statvfs("/", &stats) && !(stats.f_flag & ST_RDONLY) &&
          read_text("/etc/smokemainline-release") == "smokemainline-armhf-v1", "expected writable UDA");
}

// An overmount can hide the modules that the next boot would see.
inline void check_uda_path(const path &name) {
    struct statx root{}, entry{};
    check(!statx(AT_FDCWD, "/", 0, STATX_MNT_ID, &root) &&
          !statx(AT_FDCWD, name.c_str(), AT_SYMLINK_NOFOLLOW, STATX_MNT_ID | STATX_TYPE, &entry) &&
          (root.stx_mask & entry.stx_mask & STATX_MNT_ID) && root.stx_mnt_id == entry.stx_mnt_id &&
          !S_ISLNK(entry.stx_mode), "unexpected UDA mount or link");
}

struct File {
    int fd;
    File(const path &name, int mode) : fd(open(name.c_str(), mode | O_CLOEXEC | O_NOFOLLOW)) {
        check(fd >= 0, "k0 open device");
    }
    File(const File &) = delete;
    ~File() { close(fd); }
    string read(off_t offset, size_t length) const {
        string data(length, '\0');
        check(pread(fd, data.data(), length, offset) == ssize_t(length), "k0 media read");
        return data;
    }
    uint64_t size() const {
        uint64_t bytes;
        int sector;
        check(!ioctl(fd, BLKGETSIZE64, &bytes) && !ioctl(fd, BLKSSZGET, &sector) &&
              sector == 512 && bytes >= (16 << 20) && !(bytes % 4096), "k0 media geometry");
        return bytes;
    }
};

inline string app_pin(const path &app, const File &media, const Partitions &partitions = {}, bool first = false) {
    auto disk = app.parent_path();
    File diskfd(device(disk), O_RDONLY);
    auto length = diskfd.size();
    auto start = std::stoull(read_text(app / "start")) * 512;
    auto size = media.size();
    check(start >= 34 * 512 && start % 4096 == 0 && start <= length - 33 * 512 &&
          size <= length - 33 * 512 - start && size < (uint64_t(1) << 44) &&
          size == std::stoull(read_text(app / "size")) * 512, "APP bounds");
    auto sb = media.read(1024, 512);
    auto word = [&](size_t i) { return le32(View(sb).substr(i, 4)); };
    bool full = first && word(4) == size / 4096;
    check(word(56) == 0x0001ef53 && word(24) == 2 && !word(336) &&
          (full || word(4) == (size - (1 << 20)) / 4096) && !(word(92) & 4) &&
          (word(96) & 0x42) == 0x42 && !(word(96) & ~0x22c2) && !(word(100) & 0x200),
          "unclean APP or no dedicated tail");
    auto head = diskfd.read(0, 34 * 512), tail = diskfd.read(length - 33 * 512, 33 * 512);
    if (!partitions.empty()) check_gpt(head, tail, length / 512, partitions);
    return (full ? "app-working-v1 " : "app-tail-v1 ") + std::to_string(start) + " " + std::to_string(size) + " " +
           hex(View(sb).substr(104, 16)) + " " + hex(digest(head + tail));
}

class Device {
    static constexpr off_t reserve = 1 << 20;
    path app = partition("APP");
    bool mounted = false;
    bool writable;
    bool (*in_time)();
    off_t layout(const File &media) const {
        check((initial.empty() ? read_text(config / "layout") : initial) == app_pin(app, media, {}, !initial.empty()),
              "unprovisioned or changed k0 layout");
        return off_t(media.size() - reserve);
    }
    string initial;
    void attach() {
        if (mounted) return;
        {
            File media(device(app), O_RDONLY | O_EXCL);
            layout(media);
        }
        unsigned long flags = MS_NOSUID | MS_NODEV | MS_NOEXEC;
        if (!writable) flags |= MS_RDONLY;
        check(!mount(device(app).c_str(), mountpoint.c_str(), "ext4", flags | MS_NOATIME, nullptr),
              "mount APP");
        mounted = true;
    }
    void detach() {
        if (!mounted) return;
        check(!umount(mountpoint.c_str()), "unmount APP");
        mounted = false;
    }
public:
    Tree tree{mountpoint / "kernels", "/usr/lib/modules", proofs, check_uda_path};
    explicit Device(bool (*deadline)() = nullptr) : writable(!deadline), in_time(deadline) {
        auto uda = partition("UDA"), lnx = partition("LNX");
        root_check(uda);
        check(app.parent_path() == uda.parent_path() && lnx.parent_path() == uda.parent_path() &&
              read_text(lnx / "ro") == "1", "LNX protection");
        check_uda_path(tree.modules);
        check_uda_path(tree.proofs);
        fs::create_directory(mountpoint);
        directory(mountpoint);
        attach();
    }
    // During migration the pin is derived from both GPTs, before the
    // permanent configuration exists. No attempt sectors may be written.
    Device(const string &pin, bool write) : writable(write), in_time(nullptr), initial(pin) {
        check(!initial.empty(), "missing initial layout");
        fs::create_directory(mountpoint);
        directory(mountpoint);
        attach();
    }
    Device(const Device &) = delete;
    ~Device() { if (mounted) umount(mountpoint.c_str()); }
    Pair read_pair() {
        // ext4 changes its clean flag while mounted for writing. Always
        // close the filesystem before inspecting its on-disk geometry.
        detach();
        Pair state;
        {
            File media(device(app), O_RDONLY | O_EXCL);
            auto start = layout(media);
            state = {media.read(start, 512), media.read(start + reserve / 2, 512)};
        }
        attach();
        return state;
    }
    Pair write_sector(unsigned index, View bytes, const Pair *expected = nullptr) {
        check(initial.empty() && index <= unsigned(writable) && bytes.size() == 512, "k0 state sector");
        detach();
        File media(device(app), O_RDWR | O_EXCL);
        auto start = layout(media);
        auto offset = start + index * (reserve / 2);
        auto pair = [&] { return Pair{media.read(start, 512), media.read(start + reserve / 2, 512)}; };
        check(writable || (expected && pair() == *expected), "changed k0 attempt");
        check(writable || in_time(), "expired trial");
        check(pwrite(media.fd, bytes.data(), 512, offset) == 512 && !fsync(media.fd) &&
              media.read(offset, 512) == bytes, "k0 durable sector");
        return pair();
    }
    void plan(View bytes) {
        check(writable && mounted, "k0 publication");
        publish(tree.kernels / "plan.bin", bytes);
        detach();
        attach();
        check(tree.plan() == bytes, "k0 durable plan");
    }
    void finish() { detach(); }
};
} // namespace k0
