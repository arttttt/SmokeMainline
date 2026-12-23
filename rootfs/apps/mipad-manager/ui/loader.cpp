// SPDX-License-Identifier: GPL-2.0-only
#include "loader.hpp"
#include "../core/loader_status.hpp"
#include "../core/readiness.hpp"
#include "../k0/replacement.hpp"
#include "app.hpp"
#include "restart.hpp"
#include <memory>

using Package = std::shared_ptr<const string>; // Shared by dialogs and retries.
static LoaderView view;

void connect_loader(LoaderView target) { view = std::move(target); }

std::string loader_description() {
    LoaderStatus status;
    const auto &state = status.state;
    if (state == "plain") return _("loader.plain");
    if (state == "reboot") return _("loader.reboot_required");
    if (state == "diagnostic") return _("loader.diagnostic");
    if (state == "error") return app::explain(static_cast<UpdateIssue>(status.error));
    if (status.restorable()) return status.reason == "embedded" ? _("loader.embedded") : _("loader.damaged");
    if (!status.installed()) return _("loader.unknown");
    string text = state == "development" ? _("loader.dev") : _("loader.working");
    if (status.version != "-") text = status.version + " · " + text;
    if (status.result == "updated") text += string(" · ") + _("loader.updated");
    if (status.result == "failed") text += " · " + app::explain(static_cast<UpdateIssue>(status.error));
    return text;
}

static void submit(Package package, const string &consent = {});

// The helper names the exact state that the user agrees to erase.
static void ask_to_prepare(Package package, const string &token) {
    auto text = app::explain(UpdateIssue::k0_erase);
    const string prefix = "erase-";
    if (token.rfind(prefix, 0) != 0 || !LoaderStatus::fingerprint(token.substr(prefix.size())))
        return app::show_issue(UpdateIssue::k0_app);
    app::ask(_("loader.title"), text.c_str(), _("loader.erase_action"), ADW_RESPONSE_DESTRUCTIVE,
             [=] { submit(package, token); });
}

static void ask_to_recheck(Package package, UpdateIssue issue) {
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(_("loader.title"), app::explain(issue).c_str()));
    adw_alert_dialog_add_responses(dialog, "cancel", _("action.cancel"), "recovery", _("reboot.recovery"), nullptr);
    adw_alert_dialog_add_response(dialog, "retry", _("loader.recheck"));
    adw_alert_dialog_set_default_response(dialog, "cancel");
    adw_alert_dialog_set_close_response(dialog, "cancel");
    g_signal_connect_data(dialog, "response", G_CALLBACK(+[](AdwAlertDialog *, const char *id, gpointer data) {
        if (g_str_equal(id, "retry")) submit(*static_cast<Package *>(data));
        if (g_str_equal(id, "recovery")) confirm_restart(Destination::Recovery);
    }), new Package(package), +[](gpointer data, GClosure *) { delete static_cast<Package *>(data); }, G_CONNECT_DEFAULT);
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(app::window));
}

static void finished(Package package, int status, const string &output) {
    auto issue = static_cast<UpdateIssue>(status < 0 ? 1 : status);
    view.working(false);
    app::set_busy(false);
    if (!status) return view.note(_("updates.restarting"));
    if (issue == UpdateIssue::cancelled) return view.note(_("updates.cancelled"));
    view.note(app::explain(issue));
    if (issue == UpdateIssue::k0_erase) ask_to_prepare(package, output);
    else if (!k0::is_update(*package) && (issue == UpdateIssue::k0_layout || issue == UpdateIssue::k0_app))
        ask_to_recheck(package, issue);
    else app::show_issue(issue);
}

static void submit(Package package, const string &consent) {
    if (app::busy()) return;
    auto flags = GSubprocessFlags(G_SUBPROCESS_FLAGS_STDIN_PIPE | G_SUBPROCESS_FLAGS_STDOUT_PIPE);
    auto process = g_subprocess_new(flags, nullptr, "/usr/bin/pkexec", paths::helper, "stage-k0",
                                    consent.empty() ? nullptr : consent.c_str(), nullptr);
    if (!process) return view.note(_("updates.launch_error"));
    app::set_busy(true);
    view.note(_("loader.checking"));
    view.working(true);
    g_autoptr(GBytes) input = g_bytes_new(package->data(), package->size());
    g_subprocess_communicate_async(process, input, nullptr, +[](GObject *source, GAsyncResult *result, gpointer data) {
        std::unique_ptr<Package> package(static_cast<Package *>(data));
        g_autoptr(GSubprocess) process = G_SUBPROCESS(source);
        g_autoptr(GBytes) out = nullptr;
        if (!g_subprocess_communicate_finish(process, result, &out, nullptr, nullptr))
            g_subprocess_wait(process, nullptr, nullptr);
        gsize size = 0;
        auto text = out ? static_cast<const char *>(g_bytes_get_data(out, &size)) : nullptr;
        if (app::window) finished(*package, app::exit_status(process), string(text ? text : "", text ? size : 0));
    }, new Package(package));
}

struct Offer {
    UpdateIssue issue = UpdateIssue::none;
    string title = {};
    const char *text = nullptr, *action = nullptr;
};

static Offer offer_template(const string &bytes, const string &version, const LoaderStatus &status) {
    k0::Loader package(bytes, k0::release_key());
    if (!status.eligible() || status.key != k0::hex(k0::digest(package.key)) || status.version == package.version ||
        (!version.empty() && package.version != version)) return {UpdateIssue::k0_incompatible};
    return {UpdateIssue::none, status.version + " → " + package.version,
            _("loader.update_confirm"), _("action.update")};
}

static Offer offer_replacement(const string &bytes, const string &version, const LoaderStatus &status) {
    k0::Replacement package(bytes, k0::release_key());
    if (!version.empty() || package.dev != (status.state == "development") ||
        status.image != k0::hex(package.source) || status.key != k0::hex(k0::digest(package.key)) ||
        (status.version != "-" && status.version != package.from)) return {UpdateIssue::k0_incompatible};
    return {UpdateIssue::none, package.from + " → " + package.to,
            _("loader.update_confirm"), _("action.update")};
}

static Offer offer_installation(const string &bytes, const string &version, const LoaderStatus &status) {
    auto size = k0::First::length(bytes);
    k0::First package(k0::View(bytes).substr(0, size), k0::release_key());
    bool restore = status.restorable();
    bool fits = restore ? size < bytes.size() : // The kernel release follows.
        status.initial() && status.image == k0::hex(package.source) &&
        package.slot().release == line("/proc/sys/kernel/osrelease");
    if (!fits || (!version.empty() && package.version != version)) return {UpdateIssue::k0_kernel};
    return {UpdateIssue::none, string(restore ? _("loader.restore") : _("loader.install")) + " " + package.version,
            restore ? _("loader.restore_confirm") : _("loader.confirm"),
            restore ? _("action.restore") : _("action.install")};
}

static Offer describe(const string &bytes, const string &version) {
    LoaderStatus status;
    bool update = k0::is_update(bytes);
    if (update != status.installed() || (!version.empty() && !status.eligible()))
        return {UpdateIssue::k0_incompatible};
    if (!update) return offer_installation(bytes, version, status);
    return k0::Loader::accepts(bytes) ? offer_template(bytes, version, status)
                                      : offer_replacement(bytes, version, status);
}

void offer_loader(const string &bytes, const string &version) {
    try {
        auto offer = describe(bytes, version);
        if (offer.issue == UpdateIssue::none) offer.issue = readiness(read_battery());
        if (offer.issue != UpdateIssue::none) return app::show_issue(offer.issue);
        auto package = std::make_shared<const string>(bytes);
        app::ask(offer.title.c_str(), offer.text, offer.action, ADW_RESPONSE_SUGGESTED, [=] { submit(package); });
    } catch (const std::exception &) {
        view.note(_("loader.invalid"));
    }
}

void choose_loader() {
    if (app::busy()) return;
    g_autoptr(GtkFileDialog) dialog = gtk_file_dialog_new();
    gtk_file_dialog_set_title(dialog, _("loader.choose"));
    g_autoptr(GtkFileFilter) filter = gtk_file_filter_new();
    gtk_file_filter_add_pattern(filter, "*.k0");
    gtk_file_dialog_set_default_filter(dialog, filter);
    gtk_file_dialog_open(dialog, app::window, nullptr, +[](GObject *source, GAsyncResult *result, gpointer) {
        g_autoptr(GFile) file = gtk_file_dialog_open_finish(GTK_FILE_DIALOG(source), result, nullptr);
        if (!file || !app::window || app::busy()) return;
        g_autofree char *path = g_file_get_path(file);
        try {
            k0::check(path, "local file required");
            offer_loader(k0::read_file(path, k0::install_limit), {});
        } catch (const std::exception &) {
            view.note(_("loader.invalid"));
        }
    }, nullptr);
}
