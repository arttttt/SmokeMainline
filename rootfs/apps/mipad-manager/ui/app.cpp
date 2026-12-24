// SPDX-License-Identifier: GPL-2.0-only
#include "app.hpp"
#include "units.hpp"
#include <memory>

namespace app {
GtkWindow *window;
static bool working = false;
static std::vector<std::function<void()>> listeners;

bool busy() { return working; }

void set_busy(bool value) {
    working = value;
    if (window) gtk_window_set_deletable(window, !value);
    for (auto &listener : listeners) listener();
}

void on_change(std::function<void()> listener) {
    listeners.push_back(std::move(listener));
}

string explain(UpdateIssue issue) {
    auto battery = read_battery();
    auto level = [&](const char *message) {
        if (battery.percent < 0 || battery.percent > 100) return string(_("updates.unknown_charge"));
        return units(_("unit.battery_level"), battery.percent) + " " + message;
    };
    switch (issue) {
    case UpdateIssue::low: return level(_("updates.low"));
    case UpdateIssue::no_charge: return level(_("updates.no_charge"));
    case UpdateIssue::unknown_charge: return _("updates.unknown_charge");
    case UpdateIssue::space: return _("updates.space");
    case UpdateIssue::pending: return _("updates.pending");
    case UpdateIssue::unfinished: return _("updates.unfinished");
    case UpdateIssue::device: return _("updates.device");
    case UpdateIssue::download: return _("updates.download");
    case UpdateIssue::integrity: return _("updates.integrity");
    case UpdateIssue::changed: return _("updates.changed");
    case UpdateIssue::package: return _("updates.package");
    case UpdateIssue::incompatible: return _("updates.incompatible");
    case UpdateIssue::k0_incompatible: return _("loader.incompatible");
    case UpdateIssue::k0_write: return _("loader.write");
    case UpdateIssue::k0_kernel: return _("loader.kernel");
    case UpdateIssue::k0_layout: return _("loader.layout");
    case UpdateIssue::k0_erase: return _("loader.erase");
    case UpdateIssue::k0_app: return _("loader.app");
    case UpdateIssue::k0_modules: return _("loader.modules");
    case UpdateIssue::k0_backup: return _("loader.backup");
    case UpdateIssue::k0_readonly: return _("loader.readonly");
    case UpdateIssue::boot_layout: return _("updates.boot_layout");
    case UpdateIssue::busy: return _("updates.busy");
    case UpdateIssue::reboot: return _("reboot.failed");
    case UpdateIssue::denied: return _("updates.denied");
    default: return _("updates.install_error");
    }
}

void message(const char *title, const char *text) {
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(title, text));
    adw_alert_dialog_add_response(dialog, "close", _("action.close"));
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(window));
}

void show_issue(UpdateIssue issue) {
    message(_("updates.cannot_install"), explain(issue).c_str());
}

void ask(const char *title, const char *text, const char *accept, AdwResponseAppearance appearance,
         std::function<void()> action) {
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(title, text));
    adw_alert_dialog_add_responses(dialog, "cancel", _("action.cancel"), "accept", accept, nullptr);
    adw_alert_dialog_set_close_response(dialog, "cancel");
    adw_alert_dialog_set_default_response(dialog, "cancel");
    adw_alert_dialog_set_response_appearance(dialog, "accept", appearance);
    g_signal_connect_data(dialog, "response", G_CALLBACK(+[](AdwAlertDialog *, const char *id, gpointer data) {
        if (!busy() && g_str_equal(id, "accept")) (*static_cast<std::function<void()> *>(data))();
    }), new std::function<void()>(std::move(action)), +[](gpointer data, GClosure *) {
        delete static_cast<std::function<void()> *>(data);
    }, G_CONNECT_DEFAULT);
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(window));
}

int exit_status(GSubprocess *process) {
    return g_subprocess_get_if_exited(process) ? g_subprocess_get_exit_status(process) : -1;
}

bool run(const std::vector<string> &command, std::function<void(int)> done) {
    std::vector<const char *> args;
    for (auto &arg : command) args.push_back(arg.c_str());
    args.push_back(nullptr);
    auto process = g_subprocess_newv(args.data(), G_SUBPROCESS_FLAGS_NONE, nullptr);
    if (!process) return false;
    set_busy(true);
    g_subprocess_wait_async(process, nullptr, +[](GObject *source, GAsyncResult *result, gpointer data) {
        std::unique_ptr<std::function<void(int)>> done(static_cast<std::function<void(int)> *>(data));
        g_autoptr(GSubprocess) process = G_SUBPROCESS(source);
        int status = g_subprocess_wait_finish(process, result, nullptr) ? exit_status(process) : -1;
        if (!window) return;
        set_busy(false);
        (*done)(status);
    }, new std::function<void(int)>(std::move(done)));
    return true;
}
} // namespace app
