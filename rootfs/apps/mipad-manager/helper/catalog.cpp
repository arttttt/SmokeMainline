// SPDX-License-Identifier: GPL-2.0-only
#include "catalog.hpp"
#include "../core/status.hpp"
#include "download.hpp"
#include "loader_release.hpp"
#include "transition.hpp"
#include <sys/wait.h>
#include <iostream>
#include <optional>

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

bool newer(const Release &r) {
    if (r.id == "k0") {
        LoaderStatus boot;
        if (!boot.eligible()) return false;
        if (boot.restorable()) return true;
    }
    require(!kernel_restriction(r.id), "k0 trials unavailable", UpdateIssue::k0_readonly);
    if (working_kernel(r.id) && r.sequence <= std::stol(line(paths::k0_working))) return false;
    auto previous = line(paths::data / (r.id + ".sequence"));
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

static bool save_status(const string &id, const char *state, const Release *release = nullptr) {
    g_autoptr(GKeyFile) key = g_key_file_new();
    auto put = [&](const char *name, const string &value) {
        g_key_file_set_string(key, "release", name, value.c_str());
    };
    auto previous = status(id);
    put("installed", previous.local);
    if (working_kernel(id)) put("working", line(paths::k0_working));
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

// A damaged user cache cannot establish a release order. The new catalog
// has already passed signature verification.
static void check_order(const Release &release, const fs::path &catalog) {
    std::optional<Release> prior;
    try { prior = verify(line(catalog), release.id); }
    catch (const std::exception &) { return; }
    require(release.sequence > prior->sequence || (release.sequence == prior->sequence &&
            release.tag == prior->tag && release.checksum == prior->checksum), "older loader catalog");
}

static bool has_working_kit(const Release &release) {
    if (release.peer != "*") return false;
    FileStream file(tmpfile());
    require(bool(file), "temporary file");
    if (request(release.url(transition_name(release)), file.get(), transition_size(release), 15) == 404) return false;
    rewind(file.get());
    validate_transition(release, read_transition(file.get(), release));
    return true;
}

static const char *offer(Release &release) {
    if (!newer(release)) return "current";
    if (release.id == "k0" && !select_loader(release).found) return "no-loader";
    if (working_kernel(release.id) && !has_working_kit(release)) return "no-working-kit";
    return "available";
}

static void update_status(const string &id) {
    if (id == "k0" && !LoaderStatus().eligible()) return;
    if (auto restriction = kernel_restriction(id)) return require(save_status(id, restriction), "status");
    auto catalog = cache() / (id + ".json");
    auto text = channel_manifest(id);
    if (text.empty()) {
        // An unpublished channel has no release. Do not lose a known one.
        require(!fs::exists(catalog), "channel unavailable", UpdateIssue::download);
        return require(save_status(id, id == "k0" ? "no-loader" : "current"), "status");
    }
    auto release = verify(text, id);
    if (id == "k0" && fs::exists(catalog)) check_order(release, catalog);
    auto state = offer(release);
    require(save(catalog, text) && save_status(id, state, &release), "cache");
}

int check(const string &id) {
    try {
        update_status(id);
        return 0;
    } catch (const std::exception &e) {
        std::cerr << id << ": " << e.what() << '\n';
        if (id == "k0" || status(id).state == "unknown") save_status(id, "error");
        auto failure = dynamic_cast<const Failure *>(&e);
        return failure ? static_cast<int>(failure->issue) : 1;
    }
}

void fetch(const string &id, long expected) {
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
        require(request(r.url(transition_name(r)), file, transition_size(r), 30) == 200,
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
    execl("/usr/bin/pkexec", "pkexec", paths::helper, "stage", id.c_str(), nullptr);
    throw std::runtime_error("pkexec");
}
