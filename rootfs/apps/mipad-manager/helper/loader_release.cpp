// SPDX-License-Identifier: GPL-2.0-only
#include "loader_release.hpp"
#include "../core/loader_status.hpp"
#include "../k0/loader.hpp"
#include "download.hpp"
#include "transition.hpp"
#include <optional>

static string download(const string &url, long size) {
    FileStream file(tmpfile());
    require(bool(file), "temporary file");
    if (request(url, file.get(), size, 15) == 404) return {};
    rewind(file.get());
    string bytes(size, 0);
    require(fread(bytes.data(), 1, bytes.size(), file.get()) == bytes.size(), "short download", UpdateIssue::download);
    return bytes;
}

LoaderChoice select_loader(Release &release) {
    LoaderStatus boot;
    LoaderChoice choice;
    if (!boot.eligible()) return choice;
    require(release.size <= 65536 && release.checksum.size() == 64, "loader index size");
    auto bytes = download(release.url("k0.json"), release.size);
    require(!bytes.empty(), "loader index unavailable", UpdateIssue::download);
    require(k0::hex(k0::digest(bytes)) == release.checksum, "loader index");
    g_autoptr(JsonParser) json = json_parser_new();
    auto node = json_object_get_member(parse(json, bytes), "loader");
    require(node && JSON_NODE_HOLDS_OBJECT(node), "loader entry");
    auto item = json_node_get_object(node);
    if (!boot.matches(field(item, "key"))) return choice;
    auto size = json_object_get_int_member_with_default(item, "size", 0);
    auto hash = field(item, "sha256");
    require(size > 0 && size <= long(k0::install_limit) && LoaderStatus::fingerprint(hash), "loader limits");
    release.files = {{"loader.k0", hash, release.version, long(size)}};
    if (!boot.installed()) {
        choice.kernel = channel_manifest("kernel");
        require(!choice.kernel.empty(), "kernel channel unavailable", UpdateIssue::download);
        auto kernel = verify(choice.kernel, "kernel");
        if (download(kernel.url(records_name), k0::working_size).empty()) return choice;
    }
    choice.found = true;
    return choice;
}

// The unprivileged UI supplies an anonymous file. Return the original
// signed bytes for confirmation, in the order of unpack_loader().
void fetch_loader(Release r) {
    auto choice = select_loader(r);
    require(choice.found, "no matching loader", UpdateIssue::k0_incompatible);
    FileStream output(fdopen(3, "r+b"));
    require(bool(output), "loader file");
    auto total = r.files.front().size, remaining = total;
    std::optional<Release> kernel;
    if (!choice.kernel.empty()) {
        kernel = verify(choice.kernel, "kernel");
        remaining = total += kernel->size;
    }
    auto fetch_asset = [&](const Release &part) {
        const auto &file = part.files.front();
        auto start = ftell(output.get());
        remaining -= file.size;
        require(request(part.url(file.filename), output.get(), file.size, 300, total, remaining) == 200,
                "loader download", UpdateIssue::download);
        require(!fseek(output.get(), start, SEEK_SET), "seek");
        validate_file(output.get(), file);
        require(fgetc(output.get()) == EOF && !ferror(output.get()), "extra loader data");
    };
    fetch_asset(r);
    if (!kernel) return;
    auto records = download(kernel->url(records_name), k0::working_size);
    require(!records.empty() && fprintf(output.get(), "%s\n", choice.kernel.c_str()) > 0 &&
            fwrite(records.data(), 1, records.size(), output.get()) == records.size(), "kernel records");
    fetch_asset(*kernel);
}
