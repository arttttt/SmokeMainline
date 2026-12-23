// SPDX-License-Identifier: GPL-2.0-only
#include "k0/replacement.hpp"
#include <iostream>

template<class Operation>
void reject(Operation operation) {
    try { operation(); }
    catch (const std::runtime_error &) { return; }
    throw std::runtime_error("invalid replacement accepted");
}

int main(int argc, char **argv) try {
    using namespace k0;
    if (argc != 2) return 2;
    path root = argv[1];
    auto trusted = read_file(root / "sign.pub", 32);
    auto bytes = read_file(root / "update.k0", install_limit);
    auto old = read_file(root / "previous", 20 << 20);
    auto expected = read_file(root / "next", 20 << 20);
    auto key = read_file(root / "app.pub", 32);
    bool dev = fs::exists(root / "dev");
    for (auto off : {0, 8, 40, 72, 76, 80, 84, 88, 92, 124, 156, 188, 220, 252}) {
        bytes[off] ^= 1;
        reject([&] { Replacement wrong(bytes, trusted); });
        bytes[off] ^= 1;
    }
    Replacement change(bytes, trusted);
    reject([&] { Replacement wrong(bytes, key); });
    reject([&] { change.replace(old, trusted, dev); });
    reject([&] { change.replace(old, key, !dev); });
    if (old.size() < expected.size()) reject([&] { change.replace(old, key, dev); });
    old.resize(20 << 20, 'x');
    for (auto off : {8, 576, 2048, 2048 + int(change.previous)}) {
        old[off] ^= 1;
        reject([&] { change.replace(old, key, dev); });
        old[off] ^= 1;
    }
    auto result = change.replace(old, key, dev);
    check(result == expected, "different output from reference image");
    auto after = replaced_partition(old, result);
    check(recorded_version(change, old, old, key, dev) == change.from, "backup before write");
    check(recorded_version(change, old, after, key, dev) == change.to, "committed replacement");
    after.back() ^= 1;
    check(recorded_version(change, old, after, key, dev).empty(), "damaged partition tail");
    after = old;
    after.replace(0, 2048, result, 0, 2048);
    check(recorded_version(change, old, after, key, dev).empty(), "partial write");
    reject([&] { change.replace(result, key, dev); });
    std::cout << change.from << " -> " << change.to << " " << result.size() << " bytes\n";
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
