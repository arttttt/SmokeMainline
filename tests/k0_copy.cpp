// SPDX-License-Identifier: GPL-2.0-only
#include "k0_model.hpp"
#include <iostream>

struct Copy : k0::Copy {
    using k0::Copy::Copy;
    unsigned step = 0, cut = 0;
    void write_sector(unsigned i, k0::View bytes) {
        k0::Copy::write_sector(i, bytes);
        if (++step == cut) throw std::runtime_error("power loss");
    }
    void plan(k0::View bytes) {
        k0::Copy::plan(bytes);
        if (++step == cut) throw std::runtime_error("power loss");
    }
};

int main(int argc, char **args) try {
    if (argc != 8) return 2;
    Copy store(args[1]);
    auto key = k0::read_file(args[2], 32);
    k0::Running boot{k0::read_file(args[3], 128), args[4], k0::View(args[5]) == "dev"};
    if (k0::View(args[6]) == "confirm") {
        int calls = 0;
        auto seq = k0::confirm(store, key, boot, [&] {
            return ++calls <= std::stoi(args[7]);
        });
        std::cout << seq << '\n';
    } else {
        store.cut = std::stoi(args[7]);
        k0::install_trial(store, k0::staged(args[6]), key, boot);
    }
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
