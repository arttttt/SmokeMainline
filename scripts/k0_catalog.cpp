// SPDX-License-Identifier: GPL-2.0-only
// Inspect release-signed files using exactly the tablet's record parsers.
#include "../rootfs/apps/mipad-manager/k0/loader.hpp"
#include <iostream>

int main(int argc, char **argv) try {
    if (argc != 3) return 2;
    auto trusted = k0::release_key(argv[1]);
    auto bytes = k0::read_file(argv[2], k0::install_limit);
    using namespace k0;
    Loader update(bytes, trusted);
    std::cout << update.version << ' ' << hex(digest(update.key));
    std::cout << ' ' << hex(digest(bytes)) << '\n';
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
