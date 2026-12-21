// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "k0_store.hpp"

namespace k0 {
constexpr size_t transition_size = 1800;
constexpr size_t working_size = 576 + 512 + 136;

inline void check_working_payload(View payload, View key, View tag, View version,
                                  unsigned sequence, View checksum) {
    check(payload.size() == working_size, "working update size");
    auto plan = payload.substr(0, 576);
    check(!validate_plan(plan, key) && generation(plan) == sequence, "working update plan");
    Slot slot(plan.substr(128, 192));
    auto proof = payload.substr(1088);
    check(slot.folder == tag && slot.release == version && hex(slot.archive) == checksum &&
          validate_kit(payload.substr(576, 512), slot, key, false) == sequence &&
          signed_record(proof, key) && proof.substr(0, 40) == string("K0MOD\1\0\0", 8) + slot.hash,
          "working update mismatch");
}

inline void check_payload(View payload, View key, const Running &boot, View version,
                          unsigned sequence, View checksum) {
    check(!boot.dev && boot.result.size() == 128 && payload.size() == transition_size, "k0 transition");
    auto working = payload.substr(0, 576);
    auto plan = payload.substr(576, 576);
    auto kit = payload.substr(1152, 512);
    auto proof = payload.substr(1664);
    check(!validate_plan(working, key) && validate_plan(plan, key) &&
          working.substr(128, 192) == plan.substr(128, 192) &&
          generation(working) == generation(plan) &&
          working.substr(288, 32) == View(boot.result).substr(16, 32) &&
          field(working.substr(192, 64), boot.release), "wrong transition source");
    Slot slot(plan.substr(320, 192));
    check(validate_kit(kit, slot, key, false) == sequence && slot.release == version &&
          hex(slot.archive) == checksum && signed_record(proof, key) &&
          proof.substr(0, 40) == string("K0MOD\1\0\0", 8) + slot.hash, "wrong transition target");
}

// Use only the already verified release files. Extract the module package
// into an empty staging directory, never install it over the fallback.
template<class Extract>
Tree prepare(const path &root, View payload, View key, Extract extract) {
    Tree tree{root / "kernels", root / "pkg/usr/lib/modules", root / "proofs"};
    bool working = payload.size() == working_size;
    check(working || payload.size() == transition_size, "k0 payload size");
    auto plan = payload.substr(working ? 0 : 576, 576);
    check(validate_plan(plan, key) == !working, "k0 update mode");
    Slot slot(plan.substr(working ? 128 : 320, 192));
    auto kit = payload.substr(payload.size() - 648, 512);
    auto dest = tree.kernels / slot.folder;
    check(fs::create_directories(dest) && fs::create_directory(tree.proofs), "k0 staging");
    auto deb = root.parent_path() / "smokemainline-kernel.deb";
    check(matches(read_file(deb, 64 << 20), kit.substr(308, 32)), "k0 package");
    extract(deb, root / "pkg");
    auto image = read_file(root.parent_path() / "boot.img", 20 << 20);
    std::istringstream input(image);
    check(standalone_boot(input), "k0 release image");
    View header(image.data(), 2048);
    auto args = kit.substr(148, 128);
    check(field(header.substr(64, 512), args.substr(0, args.find('\0'))), "k0 command line");
    constexpr unsigned offsets[] = {8, 16, 40};
    size_t cursor = 2048;
    for (unsigned i = 0; i < 3; ++i) {
        size_t size = le32(header.substr(offsets[i], 4));
        check(cursor + size <= image.size(), "k0 section length");
        publish(dest / sections[i], View(image).substr(cursor, size));
        cursor += (size + 2047) & ~size_t(2047);
    }
    publish(dest / "kit.bin", kit);
    publish(tree.proofs / slot.release, payload.substr(payload.size() - 136));
    if (working) publish(dest / "select.bin", plan);
    else publish(tree.proofs / "working.bin", payload.substr(0, 576));
    publish(tree.kernels / "plan.bin", plan);
    tree.verify(slot, key, false);
    return tree;
}
} // namespace k0
