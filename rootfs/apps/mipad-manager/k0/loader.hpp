// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "first.hpp"
#include "payload.hpp"

namespace k0 {
inline string little(unsigned n) {
    string bytes(4, 0);
    for (unsigned i = 0; i < 4; ++i) bytes[i] = char(n >> (8 * i));
    return bytes;
}

// Lay out an Android v0 image. The second stage is always empty.
inline string android_image(View header, View payload, View ramdisk, View dtb) {
    string result(header);
    for (auto part : {payload, ramdisk, dtb}) {
        result += part;
        result.resize(aligned(result.size()));
    }
    return result;
}

// A public loader authorizes one template, irrespective of the previous
// version. Its only variable word is the size of the combined payload.
struct Loader {
    string version, key, code;
    unsigned word, maximum;
    bool logo;
    static bool accepts(View bytes) { return bytes.substr(0, 8) == View("K0LOAD\2\0", 8); }
    static size_t length(View bytes) {
        check(accepts(bytes) && bytes.size() >= 88, "k0 loader header");
        return 88 + size_t(le32(bytes.substr(76, 4))) + 64;
    }
    Loader(View bytes, View trusted) {
        check(accepts(bytes) && bytes.size() >= 88 + 32 + 64 && bytes.size() <= install_limit &&
              signed_record(bytes, trusted), "untrusted loader");
        version = identifier(bytes.substr(8, 32));
        key = bytes.substr(40, 32);
        word = le32(bytes.substr(72, 4));
        auto length = le32(bytes.substr(76, 4));
        maximum = le32(bytes.substr(80, 4));
        auto display = le32(bytes.substr(84, 4));
        logo = display == 1;
        code = bytes.substr(88, bytes.size() - 88 - 64);
        check(length == code.size() && !(length % 8) && !(word % 4) && word <= length - 4 &&
              le32(View(code).substr(word, 4)) == length && display <= 1 &&
              maximum > length && maximum <= (22u << 20) - (128u << 10) &&
              !zero(key) && code.find(key) != string::npos && code.find(key) == code.rfind(key),
              "invalid loader template");
    }

    // Describe the boot to k0 in the device tree of a kernel release.
    string tree(View board) const {
        string result(board);
        result.resize(board.size() + 1024);
        auto data = result.data();
        check(!fdt_check_full(string(board).data(), board.size()) &&
              !fdt_open_into(string(board).data(), data, result.size()), "kernel DTB");
        auto put = [&](const char *name, View value) {
            check(!fdt_setprop(data, fdt_path_offset(data, "/chosen"), name, value.data(), value.size()),
                  "loader DTB");
        };
        put("k0,boot-source", View("APP\0/kernels/plan.bin", 22));
        put("k0,signed-plan", "");
        put("k0,handoff", View("\0\0\0\2", 4));
        put("k0,boot-result", string(report_size, '\0'));
        if (logo) put("k0,display", View("\0\0\0\3", 4));
        check(!fdt_pack(data), "pack loader DTB");
        result.resize(fdt_totalsize(data));
        return result;
    }

    string compose(View original, View kernel, View ramdisk, View dtb) const {
        check(code.size() + kernel.size() <= maximum, "loader payload limit");
        string payload = code;
        payload.replace(word, 4, little(code.size() + kernel.size()));
        check(payload.find(key) == code.find(key) && payload.rfind(key) == code.find(key),
              "APP key overlaps size word");
        payload += kernel;
        string header(original);
        header.replace(8, 4, little(payload.size()));
        header.replace(40, 4, little(dtb.size()));
        header.replace(576, 32, 32, '\0');
        // Android v0 image ID, including the zero-length second stage.
        std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> id(EVP_MD_CTX_new(), EVP_MD_CTX_free);
        check(id && EVP_DigestInit_ex(id.get(), EVP_sha1(), nullptr) == 1, "image ID");
        for (auto part : {View(payload), ramdisk, View(""), dtb})
            check(EVP_DigestUpdate(id.get(), part.data(), part.size()) == 1 &&
                  EVP_DigestUpdate(id.get(), little(part.size()).data(), 4) == 1, "image ID");
        check(EVP_DigestFinal_ex(id.get(), reinterpret_cast<unsigned char *>(header.data() + 576),
                                 nullptr) == 1, "image ID");
        auto result = android_image(header, payload, ramdisk, dtb);
        check(original_size(result) == result.size(), "invalid loader image");
        return result;
    }

    // Replace the loader in LNX. Only the size of the boot report may
    // differ from the original device tree.
    string compose(const First &first, View current) const {
        check(first.key == key, "wrong APP key");
        auto [kernel, ramdisk] = first.payload(current);
        auto dtb = report_tree(first.dtb);
        auto chosen = fdt_path_offset(dtb.data(), "/chosen");
        check(chosen >= 0 && (logo || !fdt_getprop(dtb.data(), chosen, "k0,display", nullptr)),
              "loader display support");
        auto result = compose(first.header, kernel, ramdisk, dtb);
        check(result.size() <= current.size(), "loader image size");
        return result;
    }
};

// The installation is composed on the tablet from three published files:
// the loader, the records of a kernel release and its boot image. The
// release key signs the loader, which names the APP key. That key signs the
// records, and they contain the digest of every part of the boot image.
struct Installation {
    First first;
    InitialKit working;
    string image;

    Installation(const Loader &loader, View records, const string &boot) {
        first = describe(loader, records);
        first.source = digest(boot);
        std::istringstream input(boot);
        check(initial_kit(input, first.slot().release, hex(first.source), first.key, first.plan, first.kit, working),
              "unexpected kernel image");
        first.header = boot.substr(0, 2048);
        first.dtb = loader.tree(working.sections[2]);
        image = loader.compose(first.header, working.sections[0], working.sections[1], first.dtb);
        first.target = digest(image);
    }

    static First describe(const Loader &loader, View records) {
        check(records.size() == working_size, "k0 kernel records");
        First result;
        result.version = loader.version;
        result.key = loader.key;
        result.plan = records.substr(0, 576);
        result.kit = records.substr(576, 512);
        result.proof = records.substr(1088);
        result.verify();
        return result;
    }

    // Everything needed to recognize this installation later, except for
    // the kernel and ramdisk that stay in LNX.
    static string record(View loader, View records, View boot) {
        auto tree = 2048 + aligned(le32(boot.substr(8, 4))) + aligned(le32(boot.substr(16, 4)));
        string result(magic());
        result += loader;
        result += records;
        result += boot.substr(0, 2048);
        result += boot.substr(tree, le32(boot.substr(40, 4)));
        return result;
    }

    // Without an intact kernel in LNX the target stays empty and matches
    // no image.
    static First read(View file, View trusted, View lnx) {
        if (First::accepts(file)) return First(file, trusted);
        check(file.substr(0, 8) == magic(), "k0 installation record");
        file.remove_prefix(8);
        auto size = Loader::length(file);
        check(file.size() > size + working_size + 2048, "short installation record");
        Loader loader(file.substr(0, size), trusted);
        auto records = file.substr(size, working_size);
        file.remove_prefix(size + working_size);
        auto first = describe(loader, records);
        string boot;
        try {
            auto [kernel, ramdisk] = first.payload(lnx);
            boot = android_image(file.substr(0, 2048), kernel, ramdisk, file.substr(2048));
        } catch (const std::runtime_error &) { return first; }
        return Installation(loader, records, boot).first;
    }

private:
    static View magic() { return View("K0BASE\1\0", 8); }
};
} // namespace k0
