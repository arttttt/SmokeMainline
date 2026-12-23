// SPDX-License-Identifier: GPL-2.0-only
// Only the desktop user contacts GitHub. The privileged helper receives
// a signed manifest followed by the asset on stdin, never a user path.
#include "system.hpp"
#include "k0_model.hpp"
#include "k0_payload.hpp"
#include "k0_health.hpp"
#include "k0_install.hpp"
#include <archive.h>
#include <archive_entry.h>
#include <curl/curl.h>
#include <openssl/pem.h>
#include <json-glib/json-glib.h>
#include <sys/file.h>
#include <sys/wait.h>
#include <unistd.h>
#include <algorithm>
#include <iostream>
#include <memory>
#include <optional>
#include <set>
#include <vector>
#include <stdexcept>
#include <fcntl.h>
#include <sys/stat.h>

static const fs::path data = "/var/lib/mipad-manager";
static const fs::path pending = data / "pending";
static const char *packages[] = {"libegl-mesa0", "libgbm1", "libgl1-mesa-dri",
                                 "libglx-mesa0", "mesa-libgallium"};
constexpr long max_asset = 128 * 1024 * 1024;
struct Failure : std::runtime_error {
    UpdateIssue issue;
    Failure(UpdateIssue issue, const string &detail) : std::runtime_error(detail), issue(issue) {}
};
static void require(bool test, const string &message, UpdateIssue issue = UpdateIssue::integrity) {
    if (!test) throw Failure(issue, message);
}
static void check_ready() {
    auto issue = readiness(read_battery());
    if (issue != UpdateIssue::none) throw Failure(issue, "update prerequisites");
}
static string command(std::vector<string> args) {
    std::vector<char *> argv;
    for (auto &arg : args) argv.push_back(arg.data());
    argv.push_back(nullptr);
    int rc = -1;
    g_autofree char *out = nullptr;
    auto started = g_spawn_sync(nullptr, argv.data(), nullptr, G_SPAWN_DEFAULT, nullptr,
                                nullptr, &out, nullptr, &rc, nullptr);
    require(started && rc == 0, args.front(), args.front() == "/usr/bin/systemctl" ?
            UpdateIssue::reboot : UpdateIssue::package);
    return out ? g_strchomp(out) : "";
}
static string downloads(const string &id) {
    return "https://github.com/arttttt/" + string(id == "mesa" ? "SmokeMesa" : "SmokeMainline") +
        "/releases/download/";
}
static string asset(const string &id) {
    if (id == "k0") return "k0.json";
    if (id == "system") return string(system_package) + ".deb";
    return id == "manager" ? "mipad-manager.deb" : id + ".zip";
}
struct Release {
    string id, version, checksum, peer, tag;
    long sequence, size;
    string english, russian, date;
    SystemPlan plan;
    std::vector<Asset> files;
    string url(const string &filename) const { return downloads(id) + tag + "/" + filename; }
    long total() const {
        long result = 0;
        for (auto &file : files) result += file.size;
        return result;
    }
};
static string field(JsonObject *obj, const char *key) {
    const char *val = json_object_get_string_member_with_default(obj, key, "");
    require(val && *val, key);
    return val;
}
static JsonObject *parse(JsonParser *parser, const string &s) {
    require(json_parser_load_from_data(parser, s.data(), s.size(), nullptr), "JSON");
    auto root = json_parser_get_root(parser);
    require(root && JSON_NODE_HOLDS_OBJECT(root), "JSON object");
    return json_node_get_object(root);
}
// Only accept the exact calendar tag namespace of this component.
static string release_date(const string &id, const string &tag) {
    string prefix = id == "mesa" ? "" : id + "-";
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
static Release verify(const string &envelope, const string &id) {
    require(envelope.size() < 8192, "manifest too large");
    g_autoptr(JsonParser) json = json_parser_new();
    auto obj = parse(json, envelope);
    auto payload = field(obj, "payload");
    gsize n = 0;
    g_autofree guchar *sig = g_base64_decode(field(obj, "signature").c_str(), &n);
    FILE *f = fopen("/usr/share/mipad-manager/release.pub", "r");
    require(f, "verification key");
    auto key = PEM_read_PUBKEY(f, nullptr, nullptr, nullptr);
    fclose(f);
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    bool valid = key && ctx && n == 64 &&
        EVP_DigestVerifyInit(ctx, nullptr, nullptr, nullptr, key) == 1 &&
        EVP_DigestVerify(ctx, sig, n, reinterpret_cast<const unsigned char *>(payload.data()),
                         payload.size()) == 1;
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    require(valid, "bad signature");
    obj = parse(json, payload);
    auto seq = json_object_get_int_member_with_default(obj, "sequence", 0);
    auto bytes = json_object_get_int_member_with_default(obj, "size", 0);
    require(seq > 0 && seq <= G_MAXINT32 && bytes > 0 && bytes <= max_asset, "manifest limits");
    Release r{id, field(obj, "version"), field(obj, "sha256"), field(obj, "peer"),
              field(obj, "tag"), long(seq), long(bytes), {}, {}, {}, {}, {}};
    r.date = release_date(id, r.tag);
    if (id == "manager" || id == "system" || id == "k0")
        require(r.version == r.date && r.peer == "*", "component version");
    require(field(obj, "component") == id && field(obj, "system") == "smokemainline-armhf-v1" &&
            field(obj, "device") == "mocha" && field(obj, "url") == r.url(asset(id)) &&
            r.version.find_first_not_of("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.+:~-") == string::npos,
            "incompatible release");
    r.files.push_back({asset(id), r.checksum, r.version, r.size});
    if (id == "system") {
        auto items = json_object_get_array_member(obj, "packages");
        require(items, "missing packages");
        std::vector<Asset> entries;
        long remaining = max_asset - r.size;
        for (guint i = 0; i < json_array_get_length(items); ++i) {
            auto item = json_array_get_object_element(items, i);
            require(item, "invalid package");
            Asset pkg{field(item, "name") + ".deb", {}, field(item, "version"), 0};
            if (pkg.version != "remove") {
                release_date("system", "system-" + pkg.version);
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
            r.plan = plan_system(entries, read_inventory(), package_states());
        } catch (const std::runtime_error &error) {
            throw Failure(UpdateIssue::package, error.what());
        }
        r.files.insert(r.files.end(), r.plan.downloads.begin(), r.plan.downloads.end());
    }
    // The first releases predate signed notes. Ship their original texts with the app.
    JsonObject *notes = nullptr;
    g_autoptr(JsonParser) history = json_parser_new();
    if (json_object_has_member(obj, "changes")) {
        auto node = json_object_get_member(obj, "changes");
        require(JSON_NODE_HOLDS_OBJECT(node), "changes");
        notes = json_node_get_object(node);
    } else {
        auto path = fs::path("/usr/share/mipad-manager/history") / (r.tag + ".json");
        if (json_parser_load_from_file(history, path.c_str(), nullptr)) {
            auto root = json_parser_get_root(history);
            if (root && JSON_NODE_HOLDS_OBJECT(root)) notes = json_node_get_object(root);
        }
    }
    if (notes) {
        r.english = release_notes(notes, "en");
        r.russian = release_notes(notes, "ru");
    }
    return r;
}
static bool app_update(const Release &r) {
    if (r.id != "kernel" || !fs::exists(k0::config)) return false;
    require(!kernel_restriction(r.id), "k0 trials unavailable", UpdateIssue::k0_readonly);
    return true;
}
static string app_key() {
    return k0::read_file(k0::config / "k0-public.raw", 32);
}
static void validate_transition(const Release &r, const string &payload) {
    require(r.peer == "*", "paired k0 release", UpdateIssue::incompatible);
    if (working_kernel(r.id))
        return k0::check_working_payload(payload, app_key(), r.tag, r.version, r.sequence, r.checksum);
    k0::check_payload(payload, app_key(), k0::running(), r.version, r.sequence, r.checksum);
}
static size_t transition_size(const Release &r) {
    return working_kernel(r.id) ? k0::working_size : k0::transition_size;
}
static string read_transition(FILE *file, const Release &r) {
    string bytes(transition_size(r), 0);
    require(fread(bytes.data(), 1, bytes.size(), file) == bytes.size(), "incomplete k0 transition");
    return bytes;
}
static bool later_version(const string &candidate, const string &current) {
    const char *args[] = {"/usr/bin/dpkg", "--compare-versions", candidate.c_str(),
                          "gt", current.c_str(), nullptr};
    int rc = -1;
    auto started = g_spawn_sync(nullptr, const_cast<char **>(args), nullptr, G_SPAWN_DEFAULT,
                                nullptr, nullptr, nullptr, nullptr, &rc, nullptr);
    // dpkg returns 1 for a valid comparison that evaluated to false.
    require(started && WIFEXITED(rc) && WEXITSTATUS(rc) <= 1, "version comparison", UpdateIssue::package);
    return WEXITSTATUS(rc) == 0;
}
static bool newer(const Release &r) {
    if (r.id == "k0") {
        LoaderStatus boot;
        if (!boot.eligible()) return false;
        if (boot.restorable()) return true;
    }
    require(!kernel_restriction(r.id), "k0 trials unavailable", UpdateIssue::k0_readonly);
    if (working_kernel(r.id) && r.sequence <= std::stol(line(k0::working_file))) return false;
    auto previous = line(data / (r.id + ".sequence"));
    if (!previous.empty() && r.sequence <= std::stol(previous)) return false;
    auto current = installed(r.id);
    require(!current.empty(), "installed version", UpdateIssue::package);
    if (r.version == current) return false;
    if (current != absent && r.id != "kernel" && !later_version(r.version, current)) return false;
    for (const auto &file : r.plan.downloads) {
        const auto &states = package_states();
        auto it = states.find(fs::path(file.filename).stem().string());
        if (it != states.end() && it->second.state == "installed")
            require(later_version(file.version, it->second.version), "system package downgrade", UpdateIssue::package);
    }
    if (r.peer != "*")
        require((r.id == "kernel" || r.id == "mesa") && installed(r.id == "kernel" ? "mesa" : "kernel") == r.peer,
                "incompatible peer", UpdateIssue::incompatible);
    return true;
}

struct Sink {
    FILE *file;
    long left, total, remaining;
    unsigned last = 0;
};
static size_t receive(char *block, size_t count, size_t width, void *ctx) {
    auto sink = static_cast<Sink *>(ctx);
    auto bytes = count * width;
    if (bytes > size_t(sink->left)) return 0;
    auto written = fwrite(block, 1, bytes, sink->file);
    sink->left -= written;
    // The signed asset size is available even for chunked HTTP responses.
    // Only fetch reports progress. Metadata checks have a limit, not a size.
    if (sink->total) {
        unsigned percent = 100LL * (sink->total - sink->remaining - sink->left) / sink->total;
        if (percent > sink->last) {
            sink->last = percent;
            printf("%u\n", percent);
            fflush(stdout);
        }
    }
    return written;
}
static long request(const string &url, FILE *file, long limit, long seconds, long total = 0, long remaining = 0) {
    auto curl = curl_easy_init();
    require(curl, "curl init");
    Sink sink{file, limit, total, remaining};
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "MiPadManager/" MANAGER_VERSION);
    curl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, "https");
    curl_easy_setopt(curl, CURLOPT_REDIR_PROTOCOLS_STR, "https");
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(curl, CURLOPT_MAXREDIRS, 5L);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 6L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, seconds);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, receive);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &sink);
    curl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L);
    auto rc = curl_easy_perform(curl);
    long code = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    curl_easy_cleanup(curl);
    require(code == 404 || (rc == CURLE_OK && code == 200), "download failed", UpdateIssue::download);
    return code;
}
static string channel_manifest(const string &id) {
    FileStream file(tmpfile());
    require(bool(file), "cache");
    if (request(downloads(id) + id + "-channel/latest.json", file.get(), 8191, 15) == 404) return {};
    rewind(file.get());
    char buf[8192];
    string text(buf, fread(buf, 1, sizeof(buf), file.get()));
    if (!text.empty() && text.back() == '\n') text.pop_back();
    require(!text.empty(), "empty manifest", UpdateIssue::download);
    return text;
}

// All installed public versions use the same signed template. An installer
// belongs to one standalone kernel: the one in LNX for a first installation,
// or the published one when both partitions are rebuilt.
struct LoaderChoice {
    bool found = false;
    string kernel; // Manifest of the kernel release needed for a restore.
};
static LoaderChoice select_loader(Release &release) {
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

static bool save_status(const string &id, const char *state, const Release *release = nullptr) {
    g_autoptr(GKeyFile) key = g_key_file_new();
    auto put = [&](const char *name, const string &value) {
        g_key_file_set_string(key, "release", name, value.c_str());
    };
    auto previous = status(id);
    put("installed", previous.local);
    if (working_kernel(id)) put("working", line(k0::working_file));
    if (id == "k0") put("binding", loader_binding());
    if (!previous.local_date.empty()) put("installed_date", previous.local_date);
    put("state", state);
    if (release) {
        put("version", release->version);
        if (string(state) == "available") put("actions", release->plan.actions);
        put("date", release->date);
        put("en", release->english);
        put("ru", release->russian);
        g_key_file_set_int64(key, "release", "sequence", release->sequence);
    }
    g_autofree char *record = g_key_file_to_data(key, nullptr, nullptr);
    return record && save(cache() / (id + ".status"), record);
}
static int check(const string &id) {
    auto catalog = cache() / (id + ".json");
    try {
        if (id == "k0" && !LoaderStatus().eligible()) return 0;
        if (auto restriction = kernel_restriction(id)) {
            require(save_status(id, restriction), "status");
            return 0;
        }
        auto text = channel_manifest(id);
        if (text.empty()) {
            // An unpublished channel has no release. Do not lose a known one.
            require(!fs::exists(catalog), "channel unavailable", UpdateIssue::download);
            require(save_status(id, id == "k0" ? "no-loader" : "current"), "status");
        } else {
            auto r = verify(text, id);
            if (id == "k0" && fs::exists(catalog)) {
                // A damaged user cache cannot establish a release order.
                // The new catalog has already passed signature verification.
                std::optional<Release> prior;
                try { prior = verify(line(catalog), id); }
                catch (const std::exception &) { prior.reset(); }
                require(!prior || r.sequence > prior->sequence || (r.sequence == prior->sequence &&
                        r.tag == prior->tag && r.checksum == prior->checksum), "older loader catalog");
            }
            auto state = newer(r) ? "available" : "current";
            if (id == "k0" && string(state) == "available" && !select_loader(r).found)
                state = "no-loader";
            if (working_kernel(id) && string(state) == "available") {
                FileStream sidecar(tmpfile());
                require(bool(sidecar), "temporary file");
                if (r.peer != "*" || request(r.url("k0-working.bin"), sidecar.get(),
                                             k0::working_size, 15) == 404) {
                    state = "no-working-kit";
                } else {
                    rewind(sidecar.get());
                    validate_transition(r, read_transition(sidecar.get(), r));
                }
            }
            require(save(catalog, text) && save_status(id, state, &r),
                    "cache");
        }
        return 0;
    } catch (const std::exception &e) {
        std::cerr << id << ": " << e.what() << '\n';
        if (id == "k0" || status(id).state == "unknown") save_status(id, "error");
        auto failure = dynamic_cast<const Failure *>(&e);
        return failure ? static_cast<int>(failure->issue) : 1;
    }
}
static void validate_file(FILE *file, const Asset &r) {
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
// The unprivileged UI supplies an anonymous file. Return the original
// signed bytes for confirmation. A restore also needs the kernel release.
static void fetch_loader(Release r) {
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
static void fetch(const string &id, long expected) {
    require(!kernel_restriction(id), "k0 trials unavailable", UpdateIssue::k0_readonly);
    check_ready();
    auto text = line(cache() / (id + ".json"));
    require(!text.empty(), "missing cached manifest", UpdateIssue::changed);
    auto r = verify(text, id);
    require(r.sequence == expected && newer(r), "release changed", UpdateIssue::changed);
    if (id == "k0") return fetch_loader(r);
    FILE *file = tmpfile();
    require(file && fprintf(file, "%s\n", text.c_str()) > 0, "temporary file");
    auto offset = ftell(file);
    auto remaining = r.total();
    for (const auto &part : r.files) {
        remaining -= part.size;
        require(request(r.url(part.filename), file, part.size, 300, r.total(), remaining) == 200,
                "missing release", UpdateIssue::download);
    }
    if (app_update(r)) {
        auto name = working_kernel(id) ? "k0-working.bin" :
            "k0-" + k0::hex(k0::View(k0::running().result).substr(16, 32)) + ".bin";
        require(request(r.url(name), file, transition_size(r), 30) == 200,
                "no k0 transition for this kernel", UpdateIssue::incompatible);
    }
    // End the progress stream before pkexec or dpkg can write to it.
    require(dup2(STDERR_FILENO, STDOUT_FILENO) >= 0, "progress pipe");
    require(!fseek(file, offset, SEEK_SET), "seek");
    for (const auto &part : r.files) validate_file(file, part);
    if (app_update(r)) validate_transition(r, read_transition(file, r));
    require(fgetc(file) == EOF && !ferror(file), "unexpected payload");
    check_ready();
    rewind(file);
    require(dup2(fileno(file), STDIN_FILENO) >= 0, "pipe");
    fclose(file);
    execl("/usr/bin/pkexec", "pkexec", helper, "stage", id.c_str(), nullptr);
    throw std::runtime_error("pkexec");
}

static void device_ready() {
    require(line("/etc/smokemainline-release") == "smokemainline-armhf-v1" &&
            line("/proc/device-tree/compatible") == "xiaomi,mocha", "wrong device", UpdateIssue::device);
    check_ready();
}
static void unpack(const Release &r, const fs::path &dir) {
    std::set<string> names;
    if (r.id == "kernel") names = {"boot.img", "smokemainline-kernel.deb"};
    else for (auto name : packages) names.insert(string(name) + ".deb");
    auto zip = archive_read_new();
    archive_read_support_format_zip(zip);
    require(archive_read_open_filename(zip, (dir / asset(r.id)).c_str(), 65536) == ARCHIVE_OK, "ZIP");
    archive_entry *entry;
    int rc;
    while ((rc = archive_read_next_header(zip, &entry)) == ARCHIVE_OK) {
        const char *name = archive_entry_pathname(entry);
        require(name && names.erase(name) == 1 && archive_entry_filetype(entry) == AE_IFREG &&
                archive_entry_size(entry) > 0 && archive_entry_size(entry) <= max_asset, "ZIP contents");
        int fd = open((dir / name).c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
        require(fd >= 0 && archive_read_data_into_fd(zip, fd) == ARCHIVE_OK && !close(fd), "unpack");
    }
    archive_read_free(zip);
    require(rc == ARCHIVE_EOF && names.empty(), "incomplete ZIP");
}
static std::vector<string> inspect(const Release &r, const fs::path &dir) {
    std::vector<string> debs;
    auto add = [&](const string &name, const string &version) {
        auto file = (dir / (name + ".deb")).string();
        auto field = [&](string key) {
            return command({"/usr/bin/dpkg-deb", "-f", file, key});
        };
        require(field("Package") == name && field("Version") == version &&
                field("Architecture") == "armhf", "package metadata");
        if (r.id == "mesa") require(field("Source") == "smokemesa", "unexpected Mesa");
        if (r.id == "system") require(field("Source") == system_package, "unexpected system package");
        debs.push_back(file);
    };
    if (r.id == "mesa") {
        for (auto name : packages) add(name, r.version);
    } else {
        for (auto &file : r.plan.downloads) add(fs::path(file.filename).stem().string(), file.version);
        add(package(r.id), r.version);
    }
    if (r.id == "kernel") {
        std::ifstream boot(dir / "boot.img", std::ios::binary);
        char magic[8];
        require(boot.read(magic, 8) && string(magic, 8) == "ANDROID!" &&
                fs::file_size(dir / "boot.img") > 2048, "boot.img");
    }
    return debs;
}
static void verify_asset(const Release &r, const fs::path &dir) {
    for (auto &part : r.files) {
        auto path = dir / part.filename;
        require(fs::file_size(path) == static_cast<uintmax_t>(part.size), "asset size");
        FileStream file(fopen(path.c_str(), "rb"));
        require(bool(file), "open asset");
        validate_file(file.get(), part);
    }
}
static fs::path boot_partition(const fs::path &image) {
    require(!k0::diagnostic_boot() && !fs::exists("/proc/device-tree/chosen/k0,boot-result") &&
            !fs::exists("/proc/device-tree/chosen/k0,signed-plan") &&
            !fs::exists("/etc/smokemainline/k0") && !fs::exists(k0::backup), "kernel layout", UpdateIssue::boot_layout);
    fs::path found;
    for (const auto &dev : fs::directory_iterator("/sys/class/block")) {
        auto name = dev.path().filename().string();
        if (name.rfind("mmcblk", 0) != 0 || !fs::exists(dev.path() / "partition") ||
            line(dev.path() / "../device/type") != "MMC") continue;
        std::ifstream props(dev.path() / "uevent");
        string key;
        while (std::getline(props, key)) {
            if (key != "PARTNAME=LNX") continue;
            require(found.empty(), "ambiguous boot partition");
            found = fs::path("/dev") / name;
            require(fs::is_block_file(found) && line(dev.path() / "ro") == "0" &&
                    std::stoull(line(dev.path() / "size")) * 512 >= fs::file_size(image),
                    "boot partition", UpdateIssue::boot_layout);
        }
    }
    require(!found.empty(), "no LNX");
    std::ifstream current(found, std::ios::binary);
    std::ifstream incoming(image, std::ios::binary);
    require(standalone_boot(current) && standalone_boot(incoming),
            "expected standalone kernels", UpdateIssue::boot_layout);
    return found;
}
static void install(const Release &r, const fs::path &dir) {
    auto debs = inspect(r, dir);
    if (app_update(r)) {
        auto payload = k0::read_file(dir / "transition.bin", transition_size(r));
        validate_transition(r, payload);
        auto key = app_key();
        auto incoming = k0::prepare(dir / "incoming", payload, key, [](auto deb, auto dest) {
            command({"/usr/bin/dpkg-deb", "--extract", deb, dest});
        });
        if (working_kernel(r.id)) {
            require(dir != pending, "unexpected offline working update", UpdateIssue::changed);
            device_ready();
            k0::update_working(incoming);
            return;
        }
        k0::Device store;
        k0::install_trial(store, incoming, key, k0::running());
        store.finish();
        return;
    }
    fs::path boot = dir / "boot.img", target;
    if (r.id == "kernel") target = boot_partition(boot);
    auto apply = [](const char *op, const std::vector<string> &items, bool simulate) {
        if (items.empty()) return;
        std::vector<string> args{"/usr/bin/dpkg"};
        if (simulate) args.push_back("--no-act");
        args.push_back(op);
        args.insert(args.end(), items.begin(), items.end());
        command(args);
    };
    apply("--install", debs, true);
    apply("--remove", r.plan.remove, true);
    if (r.id == "system") {
        // Commit the new inventory last. A retry can skip completed packages.
        auto inventory = debs.back();
        debs.pop_back();
        apply("--install", debs, false);
        apply("--remove", r.plan.remove, false);
        apply("--install", {inventory}, false);
    } else {
        apply("--install", debs, false);
    }
    if (r.id != "manager") {
        std::vector<string> holds{"/usr/bin/apt-mark", "hold"};
        if (r.id == "mesa") holds.insert(holds.end(), std::begin(packages), std::end(packages));
        else holds.push_back(package(r.id));
        if (r.id == "system") {
            for (const auto &[name, version] : read_inventory()) {
                const auto &states = package_states();
                auto it = states.find(name);
                require(it != states.end() && it->second.state == "installed" &&
                        it->second.version == version && it->second.source == system_package,
                        "system package verification", UpdateIssue::package);
                holds.push_back(name);
            }
        }
        command(holds);
    }
    require(installed(r.id) == r.version, "version check");
    if (r.id == "kernel") {
        require(line("/usr/share/smokemainline/kernel-release") == r.version &&
                fs::exists(fs::path("/usr/lib/modules") / r.version / "modules.dep"), "modules");
        command({"/usr/bin/dd", "if=" + boot.string(), "of=" + target.string(),
                 "bs=1M", "conv=fsync", "status=none"});
        command({"/usr/bin/cmp", "-n", std::to_string(fs::file_size(boot)), boot, target});
    }
    require(save(data / (r.id + ".sequence"), std::to_string(r.sequence)), "installed release");
}
static void install_loader(const fs::path &dir, bool apply, const string &consent = {}) {
    auto issue = UpdateIssue::integrity;
    try {
        k0::install_loader(dir, dir / (apply ? "work" : "preview"), apply, issue, consent);
    } catch (const std::exception &e) {
        throw Failure(issue, e.what());
    }
}

static string replace_loader_checked(const string &bytes, const fs::path &dir, bool offline) {
    auto issue = UpdateIssue::integrity;
    try {
        return k0::replace_loader(bytes, dir, offline, issue);
    } catch (const std::exception &e) {
        throw Failure(issue, e.what());
    }
}

// A transient system service owns the write even if GNOME exits. It
// consumes a one-use request from the current boot under the Manager lock.
static void start_loader(const fs::path &dir, int lock) {
    auto ticket = k0::read_text("/proc/sys/kernel/random/uuid");
    k0::publish(dir / "request", k0::boot_id() + ticket);
    require(!flock(lock, LOCK_UN), "loader handoff");
    execl("/usr/bin/systemd-run", "systemd-run", "--quiet", "--wait", "--collect",
        "--unit=mipad-loader", "--property=PrivateMounts=yes", "--property=TimeoutStopSec=infinity",
        "--property=ExecStopPost=/usr/libexec/mipad-update protect-k0",
        "/usr/libexec/mipad-update", "apply-k0", ticket.c_str(), nullptr);
    throw Failure(UpdateIssue::package, "cannot start loader service");
}

// Lay out the files of one installation. A first installation takes the
// kernel from LNX. A restore brings its own signed kernel release.
static void unpack_loader(const string &bytes, const fs::path &dir) {
    auto size = k0::First::length(bytes);
    require(size <= bytes.size(), "k0 installer size");
    k0::publish(dir / "initial.k0", k0::View(bytes).substr(0, size));
    if (size == bytes.size()) {
        k0::File media(k0::device(k0::partition("LNX")), O_RDONLY | O_EXCL);
        auto image = k0::read_lnx(media);
        k0::publish(dir / "boot.img", k0::View(image).substr(0, k0::original_size(image)));
        return;
    }
    auto end = bytes.find('\n', size);
    require(end != string::npos, "kernel manifest");
    auto release = verify(bytes.substr(size, end - size), "kernel");
    k0::publish(dir / asset("kernel"), k0::View(bytes).substr(end + 1));
    verify_asset(release, dir);
    unpack(release, dir);
    command({"/usr/bin/dpkg-deb", "--extract", dir / "smokemainline-kernel.deb", dir / "package"});
}

static void stage_loader(const string &consent, int lock) {
    device_ready();
    const size_t limit = k0::install_limit + 8192 + max_asset;
    string bytes, block(1 << 20, 0);
    while (auto n = fread(block.data(), 1, block.size(), stdin)) {
        require(bytes.size() + n <= limit, "k0 file size");
        bytes.append(block, 0, n);
    }
    require(feof(stdin) && !ferror(stdin), "k0 file");
    // Without its link an unfinished offline update can never start.
    fs::remove_all(pending);
    auto dir = data / "download";
    fs::remove_all(dir);
    fs::create_directory(dir);
    try {
        if (k0::is_update(bytes)) {
            require(consent.empty() && !fs::exists(fs::symlink_status(k0::awaiting)),
                    "loader boot pending", UpdateIssue::pending);
            replace_loader_checked(bytes, dir, false);
            k0::publish(dir / "update.k0", bytes);
            k0::publish(dir / "component", "k0-update");
        } else {
            unpack_loader(bytes, dir);
            install_loader(dir, false, consent);
            fs::remove_all(dir / "preview");
            k0::publish(dir / "component", "k0");
        }
        start_loader(dir, lock);
    } catch (...) {
        fs::remove_all(dir);
        k0::report_status();
        throw;
    }
}

static void stage(const string &id) {
    device_ready();
    require(!fs::exists(pending), "pending installation", UpdateIssue::pending);
    char header[8192];
    require(fgets(header, sizeof(header), stdin) && strchr(header, '\n'), "manifest");
    auto r = verify(header, id);
    require(newer(r), "old release", UpdateIssue::changed);
    auto dir = data / "download";
    fs::remove_all(dir);
    fs::create_directory(dir);
    try {
        char block[65536];
        for (const auto &part : r.files) {
            std::ofstream out(dir / part.filename, std::ios::binary);
            for (long left = part.size; left > 0;) {
                auto n = fread(block, 1, std::min<long>(left, sizeof(block)), stdin);
                require(n > 0, "interrupted download");
                out.write(block, n);
                left -= n;
            }
            out.close();
            require(!out.fail(), "payload");
        }
        if (app_update(r)) {
            auto payload = read_transition(stdin, r);
            validate_transition(r, payload);
            k0::publish(dir / "transition.bin", payload);
        }
        require(fgetc(stdin) == EOF && !ferror(stdin), "unexpected payload");
        verify_asset(r, dir);
        if (id == "manager") {
            install(r, dir);
            fs::remove_all(dir);
            return;
        }
        if (id != "system") unpack(r, dir);
        if (working_kernel(id)) {
            // All files go to new directories. Publish the choice while
            // the verified source kernel is running, then restart once.
            install(r, dir);
            fs::remove_all(dir);
            sync();
            command({"/usr/bin/systemctl", "--no-block", "reboot"});
            return;
        }
        inspect(r, dir);
        if (id == "kernel" && !app_update(r)) boot_partition(dir / "boot.img");
        require(save(dir / "latest.json", header) && save(dir / "component", id), "pending metadata");
        fs::rename(dir, pending);
        sync();
        fs::create_symlink(pending, "/system-update");
        sync();
        command({"/usr/bin/systemctl", "--no-block", "reboot"});
    } catch (...) {
        fs::remove_all(dir);
        throw;
    }
}
static GUnixFDList *inhibit_loader() {
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SYSTEM, nullptr, nullptr);
    require(bus, "system bus", UpdateIssue::busy);
    g_autoptr(GUnixFDList) locks = nullptr;
    g_autoptr(GVariant) result = g_dbus_connection_call_with_unix_fd_list_sync(
        bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
        "Inhibit", g_variant_new("(ssss)", "sleep:shutdown", "mipad-manager", "k0", "block"),
        G_VARIANT_TYPE("(h)"), G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, &locks, nullptr, nullptr);
    require(result && locks && g_unix_fd_list_get_length(locks) == 1, "logind inhibitor", UpdateIssue::busy);
    for (auto property : {"PreparingForShutdown", "PreparingForSleep"}) {
        g_autoptr(GVariant) value = g_dbus_connection_call_sync(
            bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.DBus.Properties",
            "Get", g_variant_new("(ss)", "org.freedesktop.login1.Manager", property),
            G_VARIANT_TYPE("(v)"), G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, nullptr);
        require(value, "logind state", UpdateIssue::busy);
        g_autoptr(GVariant) flag = nullptr;
        g_variant_get(value, "(v)", &flag);
        require(g_variant_is_of_type(flag, G_VARIANT_TYPE_BOOLEAN) && !g_variant_get_boolean(flag),
                "sleep or shutdown in progress", UpdateIssue::busy);
    }
    return g_steal_pointer(&locks);
}

static void lock_packages(const k0::File &file) {
    struct flock lock{};
    lock.l_type = F_WRLCK;
    lock.l_whence = SEEK_SET;
    require(!fcntl(file.fd, F_OFD_SETLK, &lock), "package installation active", UpdateIssue::busy);
}

static void apply_loader(const fs::path &dir, const string &component) {
    device_ready();
    if (component == "k0-update") {
        auto file = k0::read_file(dir / "update.k0", k0::install_limit);
        auto target = replace_loader_checked(file, dir, true);
        save(data / "result", "k0-update written " + target);
    } else {
        require(component == "k0", "loader component");
        install_loader(dir, true);
        save(data / "result", "k0 installed");
    }
}

static void reboot_loader(bool recovery) {
    sync();
    k0::check_update_links();
    // systemctl --check-inhibitors=yes also refuses the GNOME session
    // which requested this installation. Ask logind for a hardware reboot
    // with SD_LOGIND_ROOT_CHECK_INHIBITORS and no kexec or soft reboot.
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SYSTEM, nullptr, nullptr);
    require(bus, "system bus", UpdateIssue::reboot);
    auto call = [&](const char *method, GVariant *args) {
        g_autoptr(GVariant) result = g_dbus_connection_call_sync(
            bus, "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
            method, args, G_VARIANT_TYPE_UNIT, G_DBUS_CALL_FLAGS_NONE, 15000, nullptr, nullptr);
        require(result, method, UpdateIssue::reboot);
    };
    if (recovery) call("SetRebootParameter", g_variant_new("(s)", "recovery"));
    call("RebootWithFlags", g_variant_new("(t)", guint64(1)));
}

static void live_loader(const string &ticket) {
    auto dir = data / "download";
    k0::check_uda_path(dir);
    require(ticket.size() == 36 && k0::read_file(dir / "request", 72) == k0::boot_id() + ticket &&
            !fs::exists(fs::symlink_status(pending)), "stale loader request", UpdateIssue::changed);
    require(fs::remove(dir / "request"), "loader request consumed");
    struct Cleanup {
        fs::path path;
        ~Cleanup() {
            std::error_code ec;
            fs::remove_all(path, ec);
        }
    } cleanup{dir};
    auto component = line(dir / "component");
    g_autoptr(GUnixFDList) inhibitor = inhibit_loader();
    k0::File frontend("/var/lib/dpkg/lock-frontend", O_RDWR);
    lock_packages(frontend);
    k0::File database("/var/lib/dpkg/lock", O_RDWR);
    lock_packages(database);
    try {
        apply_loader(dir, component);
    } catch (const Failure &e) {
        save(data / "result", component + " error " + std::to_string(int(e.issue)));
        k0::report_status();
        if (e.issue == UpdateIssue::k0_write) {
            g_clear_object(&inhibitor);
            reboot_loader(true);
        }
        throw;
    }
    k0::report_status();
    g_clear_object(&inhibitor);
    reboot_loader(false);
}

// ExecStopPost also runs if the writer dies while LNX is unlocked.
static void protect_loader() {
    if (!fs::exists(k0::awaiting)) return;
    auto lnx = k0::partition("LNX");
    if (k0::read_text(lnx / "ro") == "1") return;
    k0::File media(k0::device(lnx), O_RDONLY | O_EXCL);
    k0::check_node(lnx, media);
    int ro = 1;
    require(!ioctl(media.fd, BLKROSET, &ro) && k0::read_text(lnx / "ro") == "1",
            "restore LNX protection", UpdateIssue::k0_write);
}

static void offline() {
    if (!fs::is_symlink("/system-update") || fs::read_symlink("/system-update") != pending) return;
    fs::remove("/system-update");
    sync();
    auto component = line(pending / "component");
    try {
        string id = component;
        require(id == "kernel" || id == "mesa" || id == "system", "component");
        auto r = verify(line(pending / "latest.json"), id);
        device_ready();
        require(newer(r), "old release", UpdateIssue::changed);
        verify_asset(r, pending);
        if (id != "system") {
            for (auto &f : fs::directory_iterator(pending))
                if (f.path().extension() == ".deb" || f.path().filename() == "boot.img")
                    fs::remove(f.path());
            unpack(r, pending);
        }
        install(r, pending);
        save(data / "result", app_update(r) ? "kernel pending" : id + " OK");
    } catch (const std::exception &e) {
        std::cerr << "Installation failed: " << e.what() << '\n';
        save(data / "result", string("error ") + e.what());
    }
    fs::remove_all(pending);
    sync();
    command({"/usr/bin/systemctl", "--no-block", "reboot"});
}

// Offline inspection of ordinary files only. No caller-supplied key or path
// is accepted by the privileged update process.
static void inspect_initial_kit(char **args) {
    auto read = [](const fs::path &path, size_t size) {
        require(fs::is_regular_file(path) && fs::file_size(path) == size, "k0 record size");
        string bytes(size, 0);
        std::ifstream input(path, std::ios::binary);
        require(bool(input.read(bytes.data(), size)), "k0 record");
        return bytes;
    };
    require(fs::is_regular_file(args[2]), "expected an LNX image copy");
    std::ifstream image(args[2], std::ios::binary);
    k0::InitialKit kit;
    require(k0::initial_kit(image, args[3], args[4], read(args[5], 32), read(args[6], 576),
                            read(args[7], 512), kit), "initial k0 working kit", UpdateIssue::boot_layout);
    std::cout << kit.directory << '\n';
}

int main(int argc, char **argv) try {
    umask(0077);
    string mode = argc > 1 ? argv[1] : "";
    if (mode == "install-k0-copy" && argc == 8 && geteuid() != 0) {
        k0::Copy store(argv[2]);
        string profile = argv[7];
        require(profile == "public" || profile == "dev", "k0 profile");
        k0::Running boot{k0::read_file(argv[4], k0::report_size), argv[5], profile == "dev"};
        auto incoming = k0::staged(argv[3]);
        auto key = k0::read_file(argv[6], 32);
        if (k0::validate_plan(incoming.plan(), key)) {
            k0::install_trial(store, incoming, key, boot);
        } else {
            auto state = store.read_pair();
            k0::check(k0::zero(state.a) && k0::zero(state.b), "unexpected attempts");
            auto emergency = k0::read_file(fs::path(argv[2]) / "embedded.sha256", 32);
            k0::check(emergency.size() == 32, "missing embedded image digest");
            k0::install_working(store, incoming, key, boot, emergency);
        }
        return 0;
    }
    if (mode == "verify-k0-initial" && argc == 8 && geteuid() != 0) {
        inspect_initial_kit(argv);
        return 0;
    }
    if (mode == "check" && geteuid() != 0) {
        int fd = open((cache() / "lock").c_str(), O_RDWR | O_CREAT, 0600);
        require(fd >= 0 && !flock(fd, LOCK_EX), "check lock");
        int result = 0;
        for (auto id : components) {
            int code = check(id);
            if (!result) result = code;
        }
        save(cache() / "checked", std::to_string(g_get_real_time()));
        return result;
    }
    string id = argc > 2 ? argv[2] : "";
    bool manage = mode == "select-kernel" || mode == "remove-kernel";
    bool dev = mode == "install-dev" && argc == 3 && !getuid() && !geteuid();
    bool worker = (mode == "apply-k0" || mode == "protect-k0") && !getuid() && !geteuid() &&
                  getenv("INVOCATION_ID") && !getenv("PKEXEC_UID");
    if (!worker && !dev && !manage && mode != "offline" && mode != "confirm-k0" && mode != "stage-k0" && mode != "k0-status")
        require(std::find(components.begin(), components.end(), id) != components.end(), "component");
    if (mode == "fetch" && argc == 4 && geteuid() != 0) {
        fetch(id, std::stol(argv[3]));
        return 0;
    }
    require(id != "k0" || mode == "stage-k0", "use the dedicated loader installer");
    if (mode == "verify" && argc == 4 && geteuid() != 0) {
        fs::path dir = argv[3];
        auto r = verify(line(dir / "latest.json"), id);
        verify_asset(r, dir);
        if (id == "mesa" || id == "kernel") unpack(r, dir);
        inspect(r, dir);
        return 0;
    }
    require(geteuid() == 0, "authorization required");
    fs::create_directories(data);
    int fd = open((data / "lock").c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    // postinst queues the scan while the previous updater still owns this lock.
    // Mutating commands must never queue behind another installation.
    bool scan = mode == "k0-status" && argc == 2;
    require(fd >= 0 && !flock(fd, scan || mode == "protect-k0" ? LOCK_EX : (LOCK_EX | LOCK_NB)),
            "update in progress", UpdateIssue::busy);
    if (worker && mode == "protect-k0" && argc == 2) {
        protect_loader();
        return 0;
    }
    // An interrupted installation may leave this record. The loader
    // commands check it themselves, since they can repair that state.
    if (!scan && mode != "stage-k0" && mode != "apply-k0")
        require(!fs::exists(fs::symlink_status(k0::awaiting)), "loader boot pending", UpdateIssue::pending);
    if (worker && mode == "apply-k0" && argc == 3) {
        live_loader(id);
        return 0;
    }
    if (dev) {
        // Only a root SSH session on a provisioned development tablet.
        // Staging is private to this process and disappears after delivery.
        struct stat st{};
        require(!lstat(".", &st) && !st.st_uid && !(st.st_mode & 0077) &&
                !getenv("PKEXEC_UID"), "expected a private development directory");
        auto incoming = k0::staged(fs::current_path());
        k0::change_working([&](k0::Device &store, const k0::Installed &installed, const k0::Running &boot) {
            require(boot.dev && installed.state == "development" &&
                    k0::hex(k0::digest(installed.plan)) == id, "development plan changed");
            k0::install_working(store, incoming, installed.key, boot, installed.emergency, true);
        });
        return 0;
    }
    if (scan) {
        k0::report_status();
        return 0;
    }
    if (manage && argc == 4) {
        k0::kernel_action(id, argv[3], mode == "remove-kernel");
        return 0;
    }
    if (mode == "confirm-k0") {
        require(argc == 2 && fs::is_regular_file("/run/smoke/k0-trial"), "no pending k0 trial");
        auto seq = k0::accept(app_key());
        save(data / "kernel.sequence", std::to_string(seq));
        save(data / "result", "kernel OK");
        sync();
        command({"/usr/bin/systemctl", "--no-block", "reboot"});
    } else if (mode == "offline" && argc == 2) offline();
    else if (mode == "stage-k0" && (argc == 2 || argc == 3)) stage_loader(id, fd);
    else if (mode == "stage" && argc == 3) stage(id);
    else return 2;
    return 0;
} catch (const Failure &e) {
    std::cerr << e.what() << " (" << static_cast<int>(e.issue) << ")\n";
    return static_cast<int>(e.issue);
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
