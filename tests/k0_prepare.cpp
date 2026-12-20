// SPDX-License-Identifier: GPL-2.0-only
// Unprivileged Linux test. All images are disposable files in a fresh directory.
#include "k0_prepare.hpp"
#include <iostream>

int main() try {
    using namespace k0;
    check(geteuid() != 0 && fs::is_empty("."), "use a fresh directory without privileges");
    Partitions layout{{"LNX",{393216,40960}},{"APP",{524288,2613248}},{"UDA",{3923968,26849280}}};
    check(mocha_layout(layout, 30777344), "expected Mocha");
    ++layout["APP"].first;
    check(!mocha_layout(layout, 30777344), "foreign GPT");
    UpdateIssue issue = UpdateIssue::k0_app;
    fs::create_directories("inspect/lost+found");
    check(empty_for_install("inspect", issue), "empty lost+found");
    publish("inspect/lost+found/recovered", "recovered");
    check(!empty_for_install("inspect", issue), "recovered data mistaken for empty");
    fs::create_directory("inspect/kernels");
    publish("inspect/kernels/plan.bin", "unknown");
    bool blocked = false;
    try { empty_for_install("inspect", issue); }
    catch (const std::runtime_error &) { blocked = issue == UpdateIssue::k0_interrupted; }
    check(blocked, "unknown plan mistaken for Android");
    publish("./old", "Android");
    File source("old", O_RDONLY);
    prepare_image("fresh", source, Assessment{"", "", "", "erase"});
    check(source.read(0,7) == "Android", "modified input");
    File image("fresh", O_RDWR);
    auto sb = image.read(1024, 512), tail = image.read(app_bytes - app_reserve, app_reserve);
    check(classify_app(sb, tail, app_bytes) == Preparation::Ready, "empty image");
    auto original = app_hash(image);
    auto consent = approval("erase", "device", original, "installer");
    check(consent != approval("repair", "device", original, "installer") &&
          consent != approval("erase", "device2", original, "installer") &&
          consent != approval("erase", "device", original, "installer2"), "wrong confirmation");
    tail[1] = 'x';
    check(classify_app(sb, tail, app_bytes) == Preparation::Erase, "unknown tail");
    tail.replace(524288, 5, "K0TRY");
    check(classify_app(sb, tail, app_bytes) == Preparation::Recovery, "existing attempts");
    tail.assign(app_reserve, 0);
    auto dirty = sb;
    dirty[58] = 0;
    check(classify_app(dirty, tail, app_bytes) == Preparation::Repair, "unclean filesystem");
    uint32_t old_blocks = 326553;
    dirty.replace(4,4,reinterpret_cast<char *>(&old_blocks),4);
    check(classify_app(dirty, tail, app_bytes) == Preparation::Erase, "overlapping tail");
    check(pwrite(image.fd, "\0", 1, 1024+58) == 1 && !fsync(image.fd), "fixture");
    auto changed = app_hash(image);
    check(consent != approval("erase", "device", changed, "installer"), "stale confirmation");
    prepare_image("repair", image, Assessment{"",changed,"","repair"});
    File repaired("repair", O_RDONLY);
    check(app_hash(image) == changed && usable_superblock(repaired.read(1024,512), app_bytes),
          "repair touched source");
    fs::create_directories("pending/offline");
    reserve_lnx("pending/offline/reserve", "original", "package");
    fs::rename("repair", "pending/offline/reserve/APP.img");
    auto commit = [&](Battery (*battery)()) {
        commit_reserve("pending/offline", "./backup", issue, battery);
    };
    try { commit([] { return Battery{12, false, false}; }); }
    catch (const std::runtime_error &) {}
    check(issue == UpdateIssue::low && !fs::exists("backup"), "low battery blocked retry");
    fs::create_directory("backup");
    auto ready = [] { return Battery{60, false, false}; };
    try { commit(ready); } catch (const std::runtime_error &) {}
    check(issue == UpdateIssue::k0_backup && fs::is_empty("backup"), "overwrote prior backup");
    fs::remove("backup");
    commit(ready);
    fs::remove_all("pending");
    check(issue == UpdateIssue::k0_interrupted && read_file("backup/LNX.img", 8) == "original" &&
          app_hash(File("backup/APP.img", O_RDONLY)) == app_hash(repaired), "lost recovery files");
    auto written = app_hash(repaired, image.fd);
    check(written == app_hash(image),
          "readback");
    std::cout << "APP format, repair, consent and readback passed\n";
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
