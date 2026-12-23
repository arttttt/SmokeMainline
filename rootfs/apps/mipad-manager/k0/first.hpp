// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "store.hpp"
#include <openssl/pem.h>

namespace k0 {
constexpr size_t install_limit = 4 << 20;
inline string release_key(const char *path = "/usr/share/mipad-manager/release.pub") {
    auto file = fopen(path, "r");
    check(file, "release key");
    auto key = PEM_read_PUBKEY(file, nullptr, nullptr, nullptr);
    fclose(file);
    string raw(32, 0);
    size_t size = raw.size();
    bool valid = key && EVP_PKEY_id(key) == EVP_PKEY_ED25519 &&
        EVP_PKEY_get_raw_public_key(key, reinterpret_cast<unsigned char *>(raw.data()), &size) == 1;
    EVP_PKEY_free(key);
    check(valid && size == 32, "k0 release key");
    return raw;
}

inline size_t aligned(size_t n) { return (n + 2047) & ~size_t(2047); }

inline size_t original_size(View image) {
    check(image.size() >= 2048, "truncated LNX");
    size_t total = 2048;
    for (unsigned pos : {8, 16, 40}) {
        auto n = le32(image.substr(pos, 4));
        check(n && n <= (20 << 20) - total, "LNX section size");
        total += aligned(n);
    }
    return total;
}

// k0 stops before any kernel unless the firmware tree reserves exactly the
// size of its report. The old size belongs to loaders with K0BR version 1.
inline string report_tree(View dtb) {
    string tree(dtb);
    tree.resize(dtb.size() + report_size + 8);
    auto data = tree.data();
    int length = 0;
    check(!fdt_check_full(string(dtb).data(), dtb.size()) &&
          !fdt_open_into(string(dtb).data(), data, tree.size()), "bad loader DTB");
    auto node = fdt_path_offset(data, "/chosen");
    auto old = node < 0 ? nullptr : fdt_getprop(data, node, "k0,boot-result", &length);
    check(old && (size_t(length) == old_report_size || size_t(length) == report_size) &&
          zero(View(static_cast<const char *>(old), length)), "boot report reservation");
    string report(report_size, '\0');
    check(!fdt_setprop(data, node, "k0,boot-result", report.data(), report.size()) &&
          !fdt_pack(data), "resize boot report");
    tree.resize(fdt_totalsize(data));
    return tree;
}

// One kernel with the signed records needed to start it from APP.
struct SignedKernel {
    string key, plan, kit, proof;
    Slot slot() const { return Slot(View(plan).substr(128, 192)); }
    // Size and SHA-256 of the kernel, ramdisk or device tree.
    View section(size_t index) const { return View(kit).substr(340 + 36 * index, 36); }

    void verify() const {
        check(!validate_plan(plan, key) && signed_record(proof, key) &&
              proof.substr(0, 40) == string("K0MOD\1\0\0", 8) + digest(kit), "k0 kernel records");
        validate_kit(kit, slot(), key, false);
    }
};

// The emergency kernel and the first image of LNX. Every later loader
// keeps this kernel, ramdisk and device tree.
struct First : SignedKernel {
    string version, header, dtb, source, target;

    First() = default;

    // Managers before 2026.12.23.2 stored one signed installer per kernel.
    // Tablets that installed k0 with them still hold this file.
    static bool accepts(View bytes) {
        return bytes.substr(0, 8) == View("K0INIT\1\0", 8) || bytes.substr(0, 8) == View("K0INIT\2\0", 8);
    }
    First(View file, View trusted) {
        check(file.size() > 3424 + 64 && file.size() <= install_limit &&
              accepts(file) && signed_record(file, trusted), "untrusted k0 installer");
        version = identifier(file.substr(8, 32));
        unsigned length = le32(file.substr(40, 4)), tree = le32(file.substr(48, 4));
        check(length >= 32 && length <= install_limit && tree >= 40 && tree <= 2 << 20 &&
              file.size() == 3424 + length + tree + 64, "k0 record bounds");
        source = file.substr(56, 32);
        target = file.substr(88, 32);
        key = file.substr(120, 32);
        plan = file.substr(152, 576);
        kit = file.substr(728, 512);
        proof = file.substr(1240, 136);
        header = file.substr(1376, 2048);
        dtb = file.substr(3424 + length, tree);
        verify();
    }

    // Find the kernel and ramdisk in LNX, whatever loader precedes them.
    std::pair<View, View> payload(View image) const {
        auto size = original_size(image);
        auto length = le32(image.substr(8, 4)), kernel = le32(section(0)), ramdisk = le32(section(1));
        check(size <= image.size() && kernel >= 48 && length > kernel &&
              le32(image.substr(16, 4)) == ramdisk, "emergency kernel bounds");
        auto code = image.substr(2048 + length - kernel, kernel);
        auto files = image.substr(2048 + aligned(length), ramdisk);
        check(matches(code, section(0).substr(4)) && matches(files, section(1).substr(4)),
              "changed emergency kernel or ramdisk");
        return {code, files};
    }
};

inline void empty_app(const path &root) {
    directory(root);
    for (const auto &item : fs::directory_iterator(root)) {
        check(item.path().filename() == "lost+found" && fs::is_directory(item.symlink_status()) &&
              fs::is_empty(item), "APP in use");
    }
}

// Staging and verification share the actual module tree. The first
// working kernel and the embedded fallback are the same release.
inline void stage_first(const First &package, const InitialKit &working, const Tree &stage) {
    auto slot = package.slot();
    auto dest = stage.kernels / slot.folder;
    check(fs::create_directories(dest) && fs::create_directory(stage.proofs), "k0 scratch");
    for (size_t i = 0; i < working.sections.size(); ++i)
        publish(dest / sections[i], working.sections[i]);
    publish(dest / "kit.bin", package.kit);
    publish(dest / "select.bin", package.plan);
    publish(stage.proofs / slot.release, package.proof);
    publish(stage.kernels / "plan.bin", package.plan);
    stage.verify(slot, package.key, false);
}

inline void first_app(const First &package, const Tree &stage, const Tree &live) {
    empty_app(live.kernels.parent_path());
    copy_tree(stage.kernels, live.kernels);
    check(live.plan() == package.plan, "k0 plan readback");
    live.verify(package.slot(), package.key, false);
}

inline void reserve_lnx(const path &backup, View bytes, View record) {
    check(fs::create_directory(backup), "existing k0 backup");
    flush(backup.parent_path());
    bytes = bytes.substr(0, original_size(bytes));
    publish(backup / "LNX.img", bytes);
    publish(backup / "LNX.sha256", hex(digest(bytes)) + "  LNX.img\n");
    publish(backup / "installer.k0", record);
    check(read_file(backup / "LNX.img", bytes.size()) == bytes, "LNX backup verification");
}

inline string first_status(const First &package, View lnx, View report, View running) {
    if (lnx.size() < 2048 || !matches(lnx.substr(0, original_size(lnx)), package.target))
        return "interrupted";
    if (!known_report(report) || report[82] || report[80] || !zero(report.substr(84, 4)))
        return "unknown";
    if (report[5] == 2) {
        // A media failure can precede or follow a trusted working selection.
        bool selected = report[83] == 1;
        string gen(package.plan.substr(8, 8));
        std::reverse(gen.begin(), gen.end());
        bool context = selected ?
            report.substr(8, 8) == gen && matches(package.plan, report.substr(48, 32)) &&
            matches(package.kit, report.substr(88, 32)) :
            zero(report.substr(8, 8)) && zero(report.substr(48, 80));
        if (!context || report[6] || report[81] ||
            (report[7] != 3 && report[7] != (selected ? 5 : 2) &&
             (selected || report[4] == 1 || report[7] != 10)) ||
            report.substr(16, 32) != View(package.kit).substr(344, 32) ||
            running != package.slot().release) return "unknown";
        return "embedded";
    }
    boot_result(report, package.plan, running, false, false, false);
    return "working";
}
} // namespace k0
