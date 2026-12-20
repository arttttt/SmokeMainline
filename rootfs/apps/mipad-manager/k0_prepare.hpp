// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_device.hpp"
#include "k0_first.hpp"
#include "power.hpp"
#include <linux/loop.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>

namespace k0 {
inline void check_node(const path &node, const File &file) {
    struct stat st{};
    check(!fstat(file.fd, &st) && S_ISBLK(st.st_mode) &&
          read_text(node / "dev") == std::to_string(major(st.st_rdev)) + ":" +
                                      std::to_string(minor(st.st_rdev)) &&
          file.size() / 512 == std::stoull(read_text(node / "size")), "wrong partition node");
}

// Check topology independently of ext4. An invalid filesystem must never
// turn a failed device or partition lookup into an offer to erase it.
inline string app_identity(const path &lnx, const File &boot) {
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
    return hex(digest(read_text(disk / "device/cid") + std::to_string(size) + head + tail));
}

// Use a fixed-size stream even on the 32-bit target. Never interpret a short
// read as an empty partition. Recheck the whole source before committing.
inline string app_hash(const File &src, int copy = -1) {
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> hash(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    check(hash && EVP_DigestInit_ex(hash.get(), EVP_sha256(), nullptr), "APP digest");
    for (off_t pos = 0; pos < off_t(app_bytes); pos += 1 << 20) {
        auto bytes = src.read(pos, 1 << 20);
        check(EVP_DigestUpdate(hash.get(), bytes.data(), bytes.size()), "APP hash");
        if (copy >= 0)
            check(pwrite(copy, bytes.data(), bytes.size(), pos) == ssize_t(bytes.size()), "APP write");
    }
    string out(32, 0);
    check(EVP_DigestFinal_ex(hash.get(), reinterpret_cast<unsigned char *>(out.data()), nullptr),
          "APP digest result");
    if (copy >= 0) check(!fsync(copy), "APP sync");
    return hex(out);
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

struct Assessment {
    string identity, state, pin, action;
    string token(View source) const { return approval(action, identity, state, source); }
};

inline bool empty_for_install(const path &root, UpdateIssue &issue) {
    // Refuse to traverse an untrusted kernels symlink or replace a plan.
    if (fs::exists(fs::symlink_status(root / "kernels"))) {
        issue = UpdateIssue::k0_interrupted;
        check(fs::is_directory(fs::symlink_status(root / "kernels")) &&
              !fs::exists(fs::symlink_status(root / "kernels/plan.bin")) &&
              !fs::exists(fs::symlink_status(root / "kernels/plan.bin.new")), "existing k0 plan");
        issue = UpdateIssue::k0_app;
    }
    for (auto &entry : fs::directory_iterator(root)) {
        if (entry.path().filename() != "lost+found" ||
            !fs::is_directory(entry.symlink_status()) || !fs::is_empty(entry)) return false;
    }
    return true;
}

// Only the private, checked file is attached. The backing file and loop
// device are read-only and the kernel releases the mapping on final close.
inline bool empty_image(const path &image, UpdateIssue &issue) {
    File src(image, O_RDONLY), control("/dev/loop-control", O_RDWR);
    int index = ioctl(control.fd, LOOP_CTL_GET_FREE);
    check(index >= 0, "no free loop device");
    path node = "/dev/loop" + std::to_string(index);
    File loop(node, O_RDONLY);
    struct loop_config cfg{};
    cfg.fd = src.fd;
    cfg.info.lo_flags = LO_FLAGS_READ_ONLY | LO_FLAGS_AUTOCLEAR;
    check(!ioctl(loop.fd, LOOP_CONFIGURE, &cfg), "cannot attach APP copy");
    auto root = image.parent_path() / "inspect";
    check(fs::create_directory(root), "APP inspection directory");
    bool empty;
    try {
        check(!mount(node.c_str(), root.c_str(), "ext4",
                     MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOATIME, "noload"),
              "cannot inspect APP copy");
        try {
            empty = empty_for_install(root, issue);
        } catch (...) {
            umount2(root.c_str(), MNT_DETACH);
            throw;
        }
        check(!umount(root.c_str()), "APP copy busy");
    } catch (...) {
        rmdir(root.c_str());
        throw;
    }
    check(fs::remove(root), "APP inspection cleanup");
    return empty;
}

inline Assessment assess(const path &lnx, const File &boot, UpdateIssue &issue) {
    issue = UpdateIssue::k0_layout;
    Assessment result;
    result.identity = app_identity(lnx, boot);
    auto app = partition("APP");
    auto node = device(app);
    {
        File media(node, O_RDONLY);
        check_node(app, media);
        check(media.size() == app_bytes, "APP size");
    }
    int probe = open(node.c_str(), O_RDONLY | O_EXCL | O_CLOEXEC | O_NOFOLLOW);
    if (probe < 0 && errno == EBUSY) {
        result.action = "retry";
        return result;
    }
    check(probe >= 0, "APP access");
    close(probe);
    issue = UpdateIssue::k0_app;
    {
        File media(node, O_RDONLY | O_EXCL);
        check_node(app, media);
        auto kind = classify_app(media.read(1024, 512),
                                 media.read(app_bytes - app_reserve, app_reserve), app_bytes);
        if (kind == Preparation::Recovery) {
            issue = UpdateIssue::k0_interrupted;
            check(false, "existing k0 attempts");
        }
        if (kind == Preparation::Ready) result.pin = app_pin(app, media);
        else result.action = kind == Preparation::Repair ? "repair" : "erase";
    }
    if (!result.pin.empty()) {
        Device inspect(result.pin, false);
        if (!empty_for_install(mountpoint, issue)) result.action = "erase";
        if (result.action.empty()) check(fs::space(mountpoint).available >= 21 << 20, "APP space");
        inspect.finish();
    }
    if (!result.action.empty()) {
        File media(node, O_RDONLY | O_EXCL);
        check_node(app, media);
        result.state = app_hash(media);
    } else result.state = result.pin;
    return result;
}

// Only this rename makes a first installation non-restartable. A failure
// before it leaves disposable files under pending. After it, even a failed
// raw write leaves a complete, verified source outside offline cleanup.
inline void commit_reserve(const path &work, const path &backup, UpdateIssue &issue,
                           Battery (*battery)()) {
    auto reserve = work / "reserve";
    flush(reserve);
    flush(work);
    issue = battery().readiness();
    check(issue == UpdateIssue::none, "power changed");
    issue = UpdateIssue::k0_backup;
    check(!renameat2(AT_FDCWD, reserve.c_str(), AT_FDCWD, backup.c_str(), RENAME_NOREPLACE),
          "cannot publish original LNX");
    issue = UpdateIssue::k0_interrupted;
    flush(backup.parent_path());
    flush(work);
}

// Never run a formatter on a live partition. Build or repair a private file
// on UDA, verify it, then use the already checked exclusive APP descriptor.
inline void prepare_image(const path &image, const File &src, const Assessment &before) {
    check(before.action == "repair" || before.action == "erase", "APP consent");
    bool repair = before.action == "repair";
    int fd = open(image.c_str(), O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    check(fd >= 0, "APP scratch");
    int rc = ftruncate(fd, app_bytes);
    check(!close(fd) && !rc, "APP scratch size");
    if (repair) {
        File out(image, O_RDWR);
        check(app_hash(src, out.fd) == before.state, "changed APP");
        int result = fs_tool({"/usr/sbin/e2fsck", "-pf", image});
        check(result == 0 || result == 1, "manual repair required");
    } else {
        check(!fs_tool({"/usr/sbin/mke2fs", "-q", "-t", "ext4", "-b", "4096", "-I", "256",
                        "-L", "SMOKE_APP", "-O", "none,extent,filetype,sparse_super,large_file,dir_index,ext_attr",
                        "-E", "nodiscard,lazy_itable_init=0", image,
                        std::to_string((app_bytes - app_reserve) / 4096)}), "APP format");
    }
    check(fs::file_size(image) == app_bytes && !fs_tool({"/usr/sbin/e2fsck", "-fn", image}),
          "APP consistency");
    File verified(image, O_RDONLY);
    check(classify_app(verified.read(1024, 512), verified.read(app_bytes - app_reserve, app_reserve),
                       app_bytes) == Preparation::Ready, "APP geometry or tail");
}
} // namespace k0
