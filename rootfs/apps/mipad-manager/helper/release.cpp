// SPDX-License-Identifier: GPL-2.0-only
#include "release.hpp"
#include <openssl/pem.h>

string field(JsonObject *obj, const char *key) {
    const char *val = json_object_get_string_member_with_default(obj, key, "");
    require(val && *val, key);
    return val;
}

JsonObject *parse(JsonParser *parser, const string &s) {
    require(json_parser_load_from_data(parser, s.data(), s.size(), nullptr), "JSON");
    auto root = json_parser_get_root(parser);
    require(root && JSON_NODE_HOLDS_OBJECT(root), "JSON object");
    return json_node_get_object(root);
}

// Only accept the exact calendar tag namespace of this component.
static string release_date(const Component &kind, const string &tag) {
    string prefix = kind.tag;
    require(tag.compare(0, prefix.size(), prefix) == 0, "tag prefix");
    string date = tag.substr(prefix.size());
    require(date.size() >= 10 && date[4] == '.' && date[7] == '.', "tag date");
    if (date.size() > 10)
        require(date.size() > 11 && date[10] == '.' && date[11] != '0', "tag revision");
    for (size_t i = 0; i < date.size(); ++i)
        if (i != 4 && i != 7 && i != 10)
            require(g_ascii_isdigit(date[i]), "tag digits");
    auto month = static_cast<GDateMonth>(std::stoi(date.substr(5, 2)));
    require(g_date_valid_dmy(std::stoi(date.substr(8, 2)), month,
                             std::stoi(date.substr(0, 4))), "invalid date");
    return date;
}

static string release_notes(JsonObject *notes, const char *locale) {
    auto member = json_object_get_member(notes, locale);
    require(member && JSON_NODE_HOLDS_ARRAY(member), "release notes");
    auto lines = json_node_get_array(member);
    string result;
    for (guint i = 0; i < json_array_get_length(lines); ++i) {
        auto item = json_array_get_element(lines, i);
        require(json_node_get_value_type(item) == G_TYPE_STRING, "release note");
        auto text = json_node_get_string(item);
        require(text && *text, "empty note");
        if (i) result += "\n";
        result += "• ";
        result += text;
    }
    require(!result.empty(), "empty notes");
    return result;
}

// Return the payload only after its signature matches the installed key.
static string signed_payload(const string &envelope) {
    require(envelope.size() < 8192, "manifest too large");
    g_autoptr(JsonParser) json = json_parser_new();
    auto obj = parse(json, envelope);
    auto payload = field(obj, "payload");
    gsize n = 0;
    g_autofree guchar *sig = g_base64_decode(field(obj, "signature").c_str(), &n);
    FileStream file(fopen("/usr/share/mipad-manager/release.pub", "r"));
    require(bool(file), "verification key");
    auto key = PEM_read_PUBKEY(file.get(), nullptr, nullptr, nullptr);
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    bool valid = key && ctx && n == 64 &&
        EVP_DigestVerifyInit(ctx, nullptr, nullptr, nullptr, key) == 1 &&
        EVP_DigestVerify(ctx, sig, n, reinterpret_cast<const unsigned char *>(payload.data()),
                         payload.size()) == 1;
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    require(valid, "bad signature");
    return payload;
}

static SystemPlan system_packages(JsonObject *obj, long remaining) {
    auto items = json_object_get_array_member(obj, "packages");
    require(items, "missing packages");
    std::vector<Asset> entries;
    for (guint i = 0; i < json_array_get_length(items); ++i) {
        auto item = json_array_get_object_element(items, i);
        require(item, "invalid package");
        Asset pkg{field(item, "name") + ".deb", {}, field(item, "version"), 0};
        if (pkg.version != "remove") {
            release_date(component("system"), component("system").tag + pkg.version);
            auto size = json_object_get_int_member_with_default(item, "size", 0);
            require(size > 0 && size <= remaining, "system package size");
            remaining -= size;
            pkg.size = size;
            pkg.checksum = field(item, "sha256");
            require(pkg.checksum.size() == 64, "system package digest");
        }
        entries.push_back(pkg);
    }
    try {
        return plan_system(entries, read_inventory(), package_states());
    } catch (const std::runtime_error &error) {
        throw Failure(UpdateIssue::package, error.what());
    }
}

// The first releases predate signed notes. Their texts ship with the app.
static void read_notes(Release &release, JsonObject *obj) {
    JsonObject *notes = nullptr;
    g_autoptr(JsonParser) history = json_parser_new();
    if (json_object_has_member(obj, "changes")) {
        auto node = json_object_get_member(obj, "changes");
        require(JSON_NODE_HOLDS_OBJECT(node), "changes");
        notes = json_node_get_object(node);
    } else {
        auto path = fs::path("/usr/share/mipad-manager/history") / (release.tag + ".json");
        if (json_parser_load_from_file(history, path.c_str(), nullptr)) {
            auto root = json_parser_get_root(history);
            if (root && JSON_NODE_HOLDS_OBJECT(root)) notes = json_node_get_object(root);
        }
    }
    if (!notes) return;
    release.english = release_notes(notes, "en");
    release.russian = release_notes(notes, "ru");
}

Release verify(const string &envelope, const string &id) {
    auto payload = signed_payload(envelope);
    g_autoptr(JsonParser) json = json_parser_new();
    auto obj = parse(json, payload);
    auto seq = json_object_get_int_member_with_default(obj, "sequence", 0);
    auto bytes = json_object_get_int_member_with_default(obj, "size", 0);
    require(seq > 0 && seq <= G_MAXINT32 && bytes > 0 && bytes <= max_asset, "manifest limits");
    const auto &kind = component(id);
    Release r;
    r.id = id;
    r.version = field(obj, "version");
    r.checksum = field(obj, "sha256");
    r.peer = field(obj, "peer");
    r.tag = field(obj, "tag");
    r.sequence = seq;
    r.size = bytes;
    r.date = release_date(kind, r.tag);
    if (kind.dated) require(r.version == r.date && r.peer == "*", "component version");
    require(field(obj, "component") == id && field(obj, "system") == "smokemainline-armhf-v1" &&
            field(obj, "device") == "mocha" && field(obj, "url") == r.url(kind.asset) &&
            r.version.find_first_not_of("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.+:~-") == string::npos,
            "incompatible release");
    r.files.push_back({kind.asset, r.checksum, r.version, r.size});
    if (id == "system") {
        r.plan = system_packages(obj, max_asset - r.size);
        r.files.insert(r.files.end(), r.plan.downloads.begin(), r.plan.downloads.end());
    }
    read_notes(r, obj);
    return r;
}
void validate_file(FILE *file, const Asset &r) {
    g_autoptr(GChecksum) sum = g_checksum_new(G_CHECKSUM_SHA256);
    long left = r.size;
    unsigned char buf[65536];
    while (left) {
        auto n = fread(buf, 1, std::min<long>(left, sizeof(buf)), file);
        require(n > 0, "short payload");
        left -= n;
        g_checksum_update(sum, buf, n);
    }
    require(!ferror(file) && r.checksum == g_checksum_get_string(sum),
            "asset size or checksum");
}

void verify_asset(const Release &r, const fs::path &dir) {
    for (auto &part : r.files) {
        auto path = dir / part.filename;
        require(fs::file_size(path) == static_cast<uintmax_t>(part.size), "asset size");
        FileStream file(fopen(path.c_str(), "rb"));
        require(bool(file), "open asset");
        validate_file(file.get(), part);
    }
}
