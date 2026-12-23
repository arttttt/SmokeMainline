// SPDX-License-Identifier: GPL-2.0-only
#include "../rootfs/apps/mipad-manager/k0/kernel_tree.hpp"
#include <fstream>
#include <vector>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    std::ifstream input(argv[1], std::ios::binary | std::ios::ate);
    auto length = input.tellg();
    if (length <= 0 || length > (2 << 20)) return 1;
    std::vector<char> tree(length);
    return input.seekg(0).read(tree.data(), length) && kernel_tree(tree.data(), tree.size()) ? 0 : 1;
}
