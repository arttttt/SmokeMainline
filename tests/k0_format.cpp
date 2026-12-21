// SPDX-License-Identifier: GPL-2.0-only
// Privileged Linux test. No input paths. Both loop devices are backed
// by one disposable file, never by a real partition.
#include "k0_prepare.hpp"
#include <chrono>
#include <iostream>

int main() try {
    using namespace k0;
    using namespace std::chrono;
    check(geteuid() == 0 && fs::is_empty("."), "use a private empty test directory");
    for (uint64_t mib : {1276, 2929}) {
        uint64_t size = mib << 20;
        publish("./mock", "old system");
        fs::resize_file("mock", size);
        File backing("mock", O_RDWR);
        check(!unlink("mock"), "unlink test file");
        string old(app_reserve, 'X');
        check(pwrite(backing.fd, old.data(), old.size(), size - app_reserve) == ssize_t(old.size()) &&
              pwrite(backing.fd, "free", 4, 60 << 20) == 4 && !fsync(backing.fd), "test markers");
        AppLoop disk(backing, size, true);
        File partition(disk.node, O_RDWR | O_EXCL);
        bool rejected = false;
        try { format_app(partition, size - 4096); }
        catch (const std::runtime_error &) { rejected = true; }
        check(rejected && partition.read(0, 10) == "old system" &&
              partition.read(size - app_reserve, app_reserve) == old, "modified wrong geometry");
        auto start = steady_clock::now();
        format_app(partition, size);
        auto ms = duration_cast<milliseconds>(steady_clock::now() - start).count();
        check(partition.read(60 << 20, 4) == "free", "overwrote a free block");
        check(classify_app(partition.read(1024, 512), partition.read(size - app_reserve, app_reserve),
                           size) == Preparation::Ready, "unusable APP");
        struct stat st{};
        check(!fstat(backing.fd, &st) && uint64_t(st.st_blocks) * 512 < size / 4, "full copy");
        std::cout << mib << " MiB, " << ms << " ms, allocated " << st.st_blocks / 2 << " KiB\n";
    }
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
