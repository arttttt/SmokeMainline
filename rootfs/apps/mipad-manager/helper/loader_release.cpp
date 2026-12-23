// SPDX-License-Identifier: GPL-2.0-only
#include "loader_release.hpp"
#include "../core/loader_status.hpp"
#include "../k0/first.hpp"
#include "download.hpp"

LoaderChoice select_loader(Release &release) {
    LoaderStatus boot;
    LoaderChoice choice;
    if (!boot.eligible()) return choice;
    require(release.size <= 65536 && release.checksum.size() == 64, "loader index size");
    FileStream file(tmpfile());
    require(file && request(release.url("k0.json"), file.get(), release.size, 15) == 200,
            "loader index unavailable", UpdateIssue::download);
    rewind(file.get());
    string bytes(release.size, 0);
    require(fread(bytes.data(), 1, bytes.size(), file.get()) == bytes.size() &&
            k0::hex(k0::digest(bytes)) == release.checksum, "loader index");
    g_autoptr(JsonParser) json = json_parser_new();
    auto root = parse(json, bytes);
    auto entry = [&](const string &name) {
        auto node = json_object_get_member(root, name.c_str());
        require(node && JSON_NODE_HOLDS_OBJECT(node), "loader entry");
        return json_node_get_object(node);
    };
    string name = boot.asset();
    if (boot.restorable()) {
        choice.kernel = channel_manifest("kernel");
        require(!choice.kernel.empty(), "kernel channel unavailable", UpdateIssue::download);
        auto version = verify(choice.kernel, "kernel").version;
        name.clear();
        g_autoptr(GList) names = json_object_get_members(root);
        for (auto item = names; item; item = item->next) {
            string candidate = static_cast<const char *>(item->data);
            if (field(entry(candidate), "kernel") == version) name = candidate;
        }
    }
    if (name.empty() || !json_object_has_member(root, name.c_str())) return choice;
    auto item = entry(name);
    if (!boot.matches(field(item, "kernel"), field(item, "key"),
                      line("/proc/sys/kernel/osrelease"))) return choice;
    auto size = json_object_get_int_member_with_default(item, "size", 0);
    auto hash = field(item, "sha256");
    require(size > 0 && size <= long(k0::install_limit) && LoaderStatus::fingerprint(hash), "loader limits");
    release.files = {{name + ".k0", hash, release.version, long(size)}};
    choice.found = true;
    return choice;
}

// The unprivileged UI supplies an anonymous file. Return the original
// signed bytes for confirmation. A restore also needs the kernel release.
void fetch_loader(Release r) {
    auto choice = select_loader(r);
    require(choice.found, "no matching loader", UpdateIssue::k0_incompatible);
    FileStream output(fdopen(3, "r+b"));
    require(bool(output), "loader file");
    std::vector<Release> parts{r};
    if (!choice.kernel.empty()) parts.push_back(verify(choice.kernel, "kernel"));
    long total = 0;
    for (auto &part : parts) total += part.files.front().size;
    auto remaining = total;
    for (auto &part : parts) {
        const auto &file = part.files.front();
        if (part.id == "kernel")
            require(fprintf(output.get(), "%s\n", choice.kernel.c_str()) > 0, "kernel manifest");
        auto start = ftell(output.get());
        remaining -= file.size;
        require(request(part.url(file.filename), output.get(), file.size, 300, total, remaining) == 200,
                "loader download", UpdateIssue::download);
        require(!fseek(output.get(), start, SEEK_SET), "seek");
        validate_file(output.get(), file);
        require(fgetc(output.get()) == EOF && !ferror(output.get()), "extra loader data");
    }
}
