// SPDX-License-Identifier: GPL-2.0-only
// Unprivileged Linux test. All images are disposable files in a fresh directory.
#include "k0_prepare.hpp"
#include <iostream>

int main(int argc, char **argv) try {
    using namespace k0;
    check(geteuid() != 0 && fs::is_empty("."), "use a fresh directory without privileges");
    bool large = argc == 2 && string(argv[1]) == "large";
    check(argc == 1 || large, "expected [large]");
    auto sectors = large ? 122142720u : 30777344u;
    Partitions layout{{"LNX",{393216,40960}}, {"APP",{524288, large ? 5998592u : 2613248u}},
                      {"UDA", large ? Bounds{7317504,114823168} : Bounds{3923968,26849280}}};
    check(mocha_layout(layout, sectors), "expected Mocha");
    auto app_bytes = uint64_t(layout.at("APP").second) * 512;
    ++layout["APP"].first;
    check(!mocha_layout(layout, sectors), "foreign GPT");
    --layout["APP"].first;
    layout["APP"].second = layout["UDA"].first - layout["APP"].first + 8;
    check(!mocha_layout(layout, sectors), "APP overlaps UDA");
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
    fs::resize_file("old", app_bytes);
    File source("old", O_RDONLY);
    prepare_image("fresh", source, Assessment{"", "", "", "erase", app_bytes});
    check(source.read(0,7) == "Android", "modified input");
    File image("fresh", O_RDWR);
    auto sb = image.read(1024, 512), tail = image.read(app_bytes - app_reserve, app_reserve);
    check(classify_app(sb, tail, app_bytes) == Preparation::Ready, "empty image");
    publish("./short", "untouched");
    File small("short", O_RDWR);
    blocked = false;
    try { app_hash(image, app_bytes, &small); }
    catch (const std::runtime_error &) { blocked = true; }
    check(blocked && read_file("short", 9) == "untouched", "short destination modified");
    constexpr uint64_t partial = (2 << 20) + 4096;
    fs::resize_file("short", partial);
    check(app_hash(small, partial) == hex(digest(small.read(0, partial))), "partial final chunk");
    auto original = app_hash(image, app_bytes);
    check(pwrite(image.fd, "X", 1, app_bytes - 1) == 1 &&
          app_hash(image, app_bytes) != original, "missed final byte");
    check(pwrite(image.fd, "\0", 1, app_bytes - 1) == 1, "reset tail");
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
    uint32_t old_blocks = (app_bytes - app_reserve) / 4096 + 1;
    dirty.replace(4,4,reinterpret_cast<char *>(&old_blocks),4);
    check(classify_app(dirty, tail, app_bytes) == Preparation::Erase, "overlapping tail");
    check(pwrite(image.fd, "\0", 1, 1024+58) == 1 && !fsync(image.fd), "fixture");
    auto changed = app_hash(image, app_bytes);
    check(consent != approval("erase", "device", changed, "installer"), "stale confirmation");
    prepare_image("repair", image, Assessment{"", changed, "", "repair", app_bytes});
    File repaired("repair", O_RDONLY);
    check(app_hash(image, app_bytes) == changed && usable_superblock(repaired.read(1024,512), app_bytes),
          "repair touched source");
    fs::create_directories("pending/offline");
    string boot(8192, 0);
    boot.replace(0, 8, "ANDROID!");
    boot[8] = boot[16] = boot[40] = 1;
    reserve_lnx("pending/offline/reserve", boot, "package");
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
    check(issue == UpdateIssue::k0_interrupted && read_file("backup/LNX.img", boot.size()) == boot &&
          app_hash(File("backup/APP.img", O_RDONLY), app_bytes) == app_hash(repaired, app_bytes),
          "lost recovery files");
    auto written = app_hash(repaired, app_bytes, &image);
    check(written == app_hash(image, app_bytes),
          "readback");
    std::cout << "APP format, repair, consent and readback passed\n";
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
