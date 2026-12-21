// SPDX-License-Identifier: GPL-2.0-only
// Unprivileged Linux test. All images are disposable files in a fresh directory.
#include "k0_prepare.hpp"
#include <iostream>

static void check_erase(const k0::File &file, uint64_t size) {
    using namespace k0;
    UpdateIssue issue = UpdateIssue::changed;
    const string source(128, 'a'), identity(64, 'b');
    const auto state = app_hash(file, size), saved = source + identity + state;
    const auto consent = approval("erase", identity, state, source);
    int reads = 0;
    auto read = [&] { ++reads; return app_state(file, size, issue); };
    Assessment app{identity, "", "", "erase", size};
    bind_app_state(app, source, false, "", "", read);
    check(reads == 1 && app.token(source) == consent, "erase preview");
    bind_app_state(app, source, false, "", consent, read);
    check(reads == 2 && app.state == state, "confirmation reused preview");
    for (auto action : {"erase", "repair"}) {
        app = {identity, "", "", action, size};
        bind_app_state(app, source, true, saved, consent, read);
        check(reads == 2 && app.action == "erase" && app.state == state, "offline erase binding");
    }
    check(read() == app.state && reads == 3, "final erase pass");
    auto reject = [](auto test) {
        try { test(); } catch (const std::runtime_error &) { return; }
        check(false, "accepted stale erase");
    };
    for (auto bad : {string(), saved.substr(1), saved + "0", "f" + saved.substr(1),
                     source + string(64, 'd') + state, saved.substr(0, 255) + "Z"})
        reject([&] { bind_app_state(app, source, true, bad, consent, read); });
    reject([&] { bind_app_state(app, source, true, saved, "erase-bad", read); });
    for (auto action : {"", "retry"}) {
        Assessment other{identity, "", "", action, size};
        reject([&] { bind_app_state(other, source, true, saved, consent, read); });
    }
    for (auto op : {"retry", "repair"}) {
        Assessment other{identity, "", "", "repair", size};
        bind_app_state(other, source, true, saved, approval(op, identity, state, source), read);
        check(other.action == "repair" && other.state == state, "implicit erase");
    }
    check(reads == 5, "unexpected deferred read");
    for (auto pos : {uint64_t(0), size / 2, size - 1}) {
        auto old = file.read(pos, 1);
        char byte = old[0] ^ 1;
        check(pwrite(file.fd, &byte, 1, pos) == 1 && read() != state, "missed change");
        check(pwrite(file.fd, old.data(), 1, pos) == 1, "restore byte");
    }
    for (auto offset : {0, 524288}) {
        const auto pos = size - app_reserve + offset;
        auto old = file.read(pos, 5);
        check(classify_app(file.read(1024, 512), file.read(size - app_reserve, app_reserve),
                           size) != Preparation::Recovery, "existing test record");
        check(pwrite(file.fd, "K0TRY", 5, pos) == 5, "insert late record");
        reject([&] { read(); });
        check(issue == UpdateIssue::k0_interrupted, "missed attempt before hash");
        issue = UpdateIssue::changed;
        reject([&] { check_attempts(file, size, issue); });
        check(issue == UpdateIssue::k0_interrupted && file.read(pos, 5) == "K0TRY", "commit guard");
        check(pwrite(file.fd, old.data(), 5, pos) == 5, "restore record");
    }
    check(read() == state, "changed test medium");
}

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
    publish("./fresh", "Android");
    fs::resize_file("fresh", app_bytes);
    make_ext4("fresh", app_bytes - app_reserve);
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
    check_erase(small, partial);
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
    repair_image("repair", image, Assessment{"", changed, "", "repair", app_bytes});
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
