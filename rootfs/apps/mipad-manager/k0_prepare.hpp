// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_device.hpp"
#include "k0_first.hpp"
#include "power.hpp"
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
        check(!fs::exists(fs::symlink_status(mountpoint / "kernels/plan.bin")),
              "existing k0 plan");
        try {
            empty_app(mountpoint);
        } catch (const std::runtime_error &) {
            result.action = "erase";
        }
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
