// SPDX-License-Identifier: GPL-2.0-only
#include "k0_update.hpp"
#include "k0_reboot.hpp"
#include "k0_gpt.hpp"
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
    auto bytes = read_file(root / "initial.k0", install_limit);
    for (auto off : {0, 40, 56, 120, 152, 728, 1240, 1376, 3424}) {
        bytes[off] ^= 1;
        reject([&] { First wrong(bytes, key); });
        bytes[off] ^= 1;
    }
    First first(bytes, key);
    if (bytes[6] == 1)
        reject([&] { First wrong(read_file(root / "small.k0", install_limit), key); });
    auto release = first.slot().release;
    auto old = read_file(root / "old", 20 << 20);
    InitialKit working;
    reject([&] { first.wrap(old, "unknown", working); });
    old[2048] ^= 1;
    reject([&] { first.wrap(old, release, working); });
    old[2048] ^= 1;
    auto image = first.wrap(old, release, working);
    check(image == read_file(root / "expected", 20 << 20), "fallback differs from host");
    auto live_image = replaced_partition(old, image);
    auto initial = live_image;
    for (auto n : {"1", "2"}) {
        auto proof = read_file(root / (string("loader") + n + ".k0"), install_limit);
        Loader loader(proof, key);
        auto reference = read_file(root / (string("expected") + n), 20 << 20);
        check(loader.compose(first, live_image) == reference, "changed fallback");
        check(loader.compose(first, initial) == reference, "skip release");
        auto result = replaced_partition(live_image, reference);
        string fallback, emergency;
        check(identify_loader(proof, key, result, first.key, false, &first, fallback, emergency)
              == loader.version && fallback == first.source, "loader identity");
        reject([&] { identify_loader(proof, key, result, first.key, true, &first, fallback, emergency); });
        reject([&] { identify_loader(proof, key, live_image, first.key, false, &first, fallback, emergency); });
        auto damaged = result;
        damaged[2048 + loader.code.size()] ^= 1;
        reject([&] { loader.compose(first, damaged); });
        proof.back() ^= 1;
        reject([&] { Loader invalid(proof, key); });
        live_image = result;
    }
    Tree stage{root / "stage/kernels", root / "current/UDA/usr/lib/modules", root / "stage/proofs"};
    stage_first(first, working, stage);
    auto pending = root / "pending";
    fs::create_directory(pending);
    auto retry = [&] { check_pending(pending, first, bytes, old, "device"); };
    auto snapshot = hex(digest(old)) + hex(digest(bytes)) + "device";
    for (auto &item : std::map<string,string>{{"component","k0"}, {"snapshot",snapshot},
                                              {"consent",""}, {"initial.k0",bytes}}) {
        reject(retry);
        publish(pending / item.first, item.second);
    }
    retry();
    reject([&] { check_pending(pending, first, bytes, old, "other"); });
    reject([&] { check_pending(pending, first, bytes, old + "changed", "device"); });
    fs::create_directories(pending / "offline/kernels" / first.slot().folder);
    publish(pending / "offline/kernels" / first.slot().folder / "zImage.new", "cut");
    retry();
    auto reserve = pending / "offline/reserve";
    fs::create_directory(reserve);
    for (auto name : {"LNX.img.new", "LNX.sha256", "installer.k0", "APP.img", "preparing.new"}) {
        publish(reserve / name, "cut");
        retry();
    }
    publish(reserve / "unrelated", "do not replace");
    reject(retry);
    fs::remove(reserve / "unrelated");
    publish(pending / "unrelated", "do not replace");
    reject(retry);
    fs::remove(pending / "unrelated");
    fs::create_symlink(root / "old", pending / "offline/prepared.img");
    reject(retry);
    check(read_file(root / "old", old.size()) == old, "foreign pending target");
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
    reject([&] { first.wrap(installed, release, working); });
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
