// SPDX-License-Identifier: GPL-2.0-only
#include "k0/replacement.hpp"
#include "k0/reboot.hpp"
#include "k0/gpt.hpp"
#include <iostream>

template<class Operation>
void reject(Operation operation) {
    try { operation(); }
    catch (const std::runtime_error &) { return; }
    throw std::runtime_error("invalid input accepted");
}

int main(int argc, char **args) try {
    using namespace k0;
    if (argc != 2 && argc != 3) return 2;
    path root = args[1];
    if (fs::exists(root / "head")) {
        auto head = read_file(root / "head", 34 * 512), tail = read_file(root / "tail", 33 * 512);
        Partitions layout{{"APP", {2048, 1024}}, {"LNX", {4096, 1024}}, {"UDA", {5120, 1024}}};
        if (argc == 3 && string(args[2]) == "invalid") {
            reject([&] { check_gpt(head, tail, 8192, layout); });
            return 0;
        }
        check_gpt(head, tail, 8192, layout);
        for (auto off : {512, 528, 1024, 1080}) {
            head[off] ^= 1;
            reject([&] { check_gpt(head, tail, 8192, layout); });
            head[off] ^= 1;
        }
        int offset = (lba(tail, 32 * 512 + 72) - 8159) * 512;
        for (auto off : {offset, 32 * 512, 32 * 512 + 16}) {
            tail[off] ^= 1;
            reject([&] { check_gpt(head, tail, 8192, layout); });
            tail[off] ^= 1;
        }
        layout["APP"].first++;
        reject([&] { check_gpt(head, tail, 8192, layout); });
    }
    if (argc == 3) return 0;
    auto key = read_file(root / "sign.pub", 32);
    auto old = read_file(root / "old", 20 << 20);
    auto file = [&](const string &name) { return read_file(root / name, 20 << 20); };
    // Later loaders keep the emergency kernel of any first installation.
    auto upgrade = [&](const First &first, const string &installed) {
        auto live = installed;
        for (string n : {"1", "2"}) {
            auto proof = file("loader" + n + ".k0"), reference = file("expected" + n);
            Loader loader(proof, key);
            check(loader.compose(first, live) == reference, "changed fallback");
            check(loader.compose(first, installed) == reference, "skip release");
            auto result = replaced_partition(live, reference);
            string fallback, emergency;
            check(identify_loader(proof, key, result, first.key, false, &first, fallback, emergency)
                  == loader.version && fallback == first.source, "loader identity");
            reject([&] { identify_loader(proof, key, result, first.key, true, &first, fallback, emergency); });
            reject([&] { identify_loader(proof, key, live, first.key, false, &first, fallback, emergency); });
            auto damaged = result;
            damaged[2048 + loader.code.size()] ^= 1;
            reject([&] { loader.compose(first, damaged); });
            proof.back() ^= 1;
            reject([&] { Loader invalid(proof, key); });
            live = result;
        }
        return live;
    };
    for (string n : {"1", "2"}) {
        auto bytes = file("legacy" + n + ".k0");
        for (auto off : {0, 40, 56, 120, 152, 728, 1240, 1376, 3424}) {
            bytes[off] ^= 1;
            reject([&] { Installation::read(bytes, key, old); });
            bytes[off] ^= 1;
        }
        auto image = file("expected-legacy" + n);
        auto first = Installation::read(bytes, key, old);
        check(matches(image, first.target), "legacy image");
        upgrade(first, replaced_partition(old, image));
    }
    auto boot = file("boot.img"), code = file("loader0.k0"), records = file("current/k0-working.bin");
    Loader loader(code, key);
    check(Loader::length(code) == code.size() && Loader::length(code + "kernel") == code.size() &&
          is_update(code) && !is_update(code + "kernel"), "loader length");
    for (auto off : {64, 580, 2048}) {
        boot[off] ^= 1;
        reject([&] { Installation wrong(loader, records, boot); });
        boot[off] ^= 1;
    }
    for (auto off : {0, 576, 1088, 1223}) {
        records[off] ^= 1;
        reject([&] { Installation wrong(loader, records, boot); });
        records[off] ^= 1;
    }
    check(Installation(Loader(file("loader-plain.k0"), key), records, boot).image == file("expected-plain"),
          "image without a logo differs from host");
    Installation setup(loader, records, boot);
    const auto &first = setup.first;
    const auto &working = setup.working;
    const auto &image = setup.image;
    check(image == file("expected0"), "image differs from host");
    auto release = first.slot().release;
    auto live_image = upgrade(first, replaced_partition(old, image));
    auto bytes = Installation::record(code, records, boot);
    for (auto &lnx : {replaced_partition(old, image), live_image}) {
        auto saved = Installation::read(bytes, key, lnx);
        check(saved.target == first.target && saved.source == first.source && saved.dtb == first.dtb &&
              saved.header == first.header && saved.plan == first.plan && saved.version == first.version,
              "installation record");
    }
    auto torn = replaced_partition(old, image);
    torn[2048 + loader.code.size()] ^= 1;
    check(Installation::read(bytes, key, torn).target.empty() &&
          first_status(Installation::read(bytes, key, torn), torn, "", release) == "interrupted", "torn LNX");
    for (size_t off : {size_t(0), size_t(20), code.size() + 8, bytes.size() - 1}) {
        bytes[off] ^= 1;
        reject([&] { Installation::read(bytes, key, live_image); });
        bytes[off] ^= 1;
    }
    Tree stage{root / "stage/kernels", root / "current/UDA/usr/lib/modules", root / "stage/proofs"};
    stage_first(first, working, stage);
    auto backup = root / "backup";
    reserve_lnx(backup, old, bytes);
    reject([&] { reserve_lnx(backup, old, bytes); });
    check(read_file(backup / "LNX.img", old.size()) == old.substr(0, original_size(old)), "backup mismatch");
    Tree live{root / "media/APP/kernels", stage.modules, root / "proofs"};
    fs::create_directories(root / "media/APP");
    copy_tree(stage.proofs, live.proofs);
    publish(root / "media/APP/keep", "preserve");
    reject([&] { first_app(first, stage, live); });
    check(read_file(root / "media/APP/keep", 8) == "preserve", "occupied APP changed");
    fs::rename(root / "media/APP/keep", root / "keep");
    first_app(first, stage, live);
    reject([&] { first_app(first, stage, live); });
    check(first_status(first, old, "", release) == "interrupted", "missing interruption");
    auto installed = image + old.substr(image.size());
    check(first_status(first, installed, "", release) == "unknown", "RAM mistaken for APP");
    for (char format : {'\1', '\2'}) {
    string report("K0BR\1\1\1\0", 8);
    report[4] = format;
    string gen = first.plan.substr(8, 8);
    std::reverse(gen.begin(), gen.end());
    report += gen + digest(first.kit) + digest(first.plan);
    report.resize(83);
    report += '\1';
    report.resize(88);
    report += digest(first.kit);
    report.resize(128);
    if (format == 2) {
        check(first_status(first, installed, report, release) == "unknown", "short report");
        report += string("\1\3APP", 5) + string(43, '\0');
        for (auto off : {120, 128, 129, 132, 133, 175}) {
            report[off] ^= 1;
            check(first_status(first, installed, report, release) == "unknown", "wrong report source");
            report[off] ^= 1;
        }
    }
    check(first_status(first, installed, report, release) == "working", "working boot");
    const string session = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
    const string next = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb";
    using Phase = BootReceipt::Phase;
    for (bool update : {false, true}) {
        auto &target = update ? live_image : installed;
        BootReceipt receipt{session, hex(digest(target)), BootReceipt::bind("device", "pin", first.plan), update};
        auto record = receipt.encode();
        reject([&] { BootReceipt::parse(record.substr(1)); });
        reject([&] { BootReceipt::parse(record + "0"); });
        for (auto off : {0, 8, 36, 37, 101}) {
            auto bad = record;
            bad[off] = 'Z';
            reject([&] { BootReceipt::parse(bad); });
        }
        publish(root / "awaiting", record);
        for (int scan = 0; scan < 2; ++scan) {
            auto gate = BootReceipt::parse(read_file(root / "awaiting", 165));
            check(gate.phase(session, target) == Phase::Restart && fs::exists(backup / "LNX.img"),
                  "premature confirmation after deferred reboot");
        }
        auto gate = BootReceipt::parse(read_file(root / "awaiting", 165));
        auto torn = target;
        torn.back() ^= 1;
        check(gate.phase(next, torn) == Phase::WrongImage && gate.phase(next, old) == Phase::WrongImage &&
              gate.phase(next, target) == Phase::Verify, "wrong boot gate");
        check(gate.matches_boot(update, "device", "pin", first.plan) &&
              !gate.matches_boot(!update, "device", "pin", first.plan) &&
              !gate.matches_boot(update, "other", "pin", first.plan) &&
              !gate.matches_boot(update, "device", "other", first.plan) &&
              !gate.matches_boot(update, "device", "pin", "other"), "changed boot binding");
        fs::remove(root / "awaiting");
    }
    report[48] ^= 1;
    reject([&] { first_status(first, installed, report, release); });
    report.replace(5, 3, "\2\0\5", 3);
    report.replace(16, 32, digest(working.sections[0]));
    check(first_status(first, installed, report, release) == "unknown", "wrong fallback plan");
    report[48] ^= 1;
    check(first_status(first, installed, report, release) == "embedded", "missing working kit");
    report[7] = 2;
    report.replace(8, 8, 8, '\0');
    report.replace(48, 80, 80, '\0');
    check(first_status(first, installed, report, release) == "embedded", "invalid APP plan");
    report[7] = 10;
    check(first_status(first, installed, report, release) == (format == 2 ? "embedded" : "unknown"),
          "unclean APP filesystem");
    report[7] = 7;
    check(first_status(first, installed, report, release) == "unknown", "unexpected trial");
    }
    std::cout << "verified " << first.version << " / " << release << " / " << image.size() << "\n";
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
