// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_store.hpp"
#include <sys/file.h>
#include <sys/stat.h>

namespace k0 {
inline Tree staged(const path &root) {
    return {root / "APP/kernels", root / "UDA/usr/lib/modules", root / "manager"};
}

// The model has a directory for ext4 and a separate copy of the reserved
// final MiB. Never accept device nodes or an arbitrary partition offset.
class Copy {
    int fd;
public:
    Tree tree;
    explicit Copy(const path &root) : tree(staged(root)) {
        auto file = root / "tail.bin";
        check(fs::is_regular_file(fs::symlink_status(file)), "missing APP tail copy");
        fd = open(file.c_str(), O_RDWR | O_NOFOLLOW | O_CLOEXEC);
        struct stat st{};
        if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size != 1048576 ||
            st.st_nlink != 1 || flock(fd, LOCK_EX | LOCK_NB)) {
            if (fd >= 0) close(fd);
            throw std::runtime_error("invalid or busy APP tail copy");
        }
    }
    Copy(const Copy &) = delete;
    ~Copy() { close(fd); }
    Pair read_pair() const {
        Pair state{string(512, 0), string(512, 0)};
        check(pread(fd, state.a.data(), 512, 0) == 512 &&
              pread(fd, state.b.data(), 512, 524288) == 512, "k0 state");
        return state;
    }
    Pair write_sector(unsigned index, View bytes, const Pair *expected = nullptr) {
        check(!expected || *expected == read_pair(), "changed k0 attempt");
        check(index <= 1 && bytes.size() == 512 &&
              pwrite(fd, bytes.data(), 512, index * 524288) == 512 && !fsync(fd), "k0 sector");
        return read_pair();
    }
    void plan(View bytes) { publish(tree.kernels / "plan.bin", bytes, true); }
};
} // namespace k0
