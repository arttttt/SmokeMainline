// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <libfdt.h>
#include <string_view>

// Shared by the release signer and the Manager. Only an input DT belongs
// in a Linux image. k0 supplies boot results and live framebuffer nodes.
inline bool kernel_tree(const void *tree, size_t size) {
    using namespace std::literals;
    if (fdt_check_full(tree, size) || fdt_totalsize(tree) != size ||
        fdt_node_check_compatible(tree, 0, "xiaomi,mocha")) return false;

    constexpr auto marker = "k0,framebuffer-handoff-v1"sv;
    int length;
    auto ref = fdt_getprop(tree, 0, marker.data(), &length);
    if (ref && length != 4) return false;
    auto handle = ref ? fdt32_ld(static_cast<const fdt32_t *>(ref)) : 0;
    if (ref && (!handle || handle == UINT32_MAX)) return false;

    int bus = -1, dc = -1, chosen = -1;
    bool requested = false, bound = false, compatible = false;
    int depth = -1, node = -1;
    while ((node = fdt_next_node(tree, node, &depth)) >= 0 && depth >= 0) {
        const char *name = fdt_get_name(tree, node, nullptr);
        if (!name || std::string_view(name).substr(0, 3) == "k0,") return false;
        if (depth == 1 && name == "chosen"sv) {
            if (chosen >= 0 || fdt_first_subnode(tree, node) != -FDT_ERR_NOTFOUND)
                return false;
            chosen = node;
        }
        if (depth == 1 && name == "host1x@50000000"sv) {
            if (bus >= 0) return false;
            bus = node;
        }
        if (depth == 2 && name == "dc@54200000"sv && bus >= 0 &&
            fdt_parent_offset(tree, node) == bus) {
            if (dc >= 0) return false;
            dc = node;
        }
        bool status = false, alias = false;
        int pos;
        fdt_for_each_property_offset(pos, tree, node) {
            const char *key = nullptr;
            auto raw = fdt_getprop_by_offset(tree, pos, &key, &length);
            if (!raw || !key || length < 0) return false;
            std::string_view prop(key), value(static_cast<const char *>(raw), length);
            if (prop.substr(0, 3) == "k0,") {
                if (node != 0 || prop != marker || requested || !ref) return false;
                requested = true;
            }
            if (prop == "compatible" &&
                fdt_stringlist_contains(value.data(), length, "simple-framebuffer")) return false;
            if (!ref) continue;
            if (node == dc && prop == "compatible") {
                if (compatible || value.empty() || value.back() != '\0' ||
                    !fdt_stringlist_contains(value.data(), length, "nvidia,tegra124-dc"))
                    return false;
                compatible = true;
            }
            if ((node == bus || node == dc) && prop == "status") {
                if (status || (value != "okay\0"sv && value != "ok\0"sv)) return false;
                status = true;
            }
            if (prop == "phandle" || prop == "linux,phandle") {
                bool matches = length == 4 && fdt32_ld(static_cast<const fdt32_t *>(raw)) == handle;
                if (node == dc) {
                    bool &seen = prop == "phandle" ? bound : alias;
                    if (seen || !matches) return false;
                    seen = true;
                } else if (matches) return false;
            }
        }
        if (pos != -FDT_ERR_NOTFOUND) return false;
    }
    return depth == -1 && node >= 0 && chosen >= 0 &&
           (!ref || (requested && bound && compatible));
}
