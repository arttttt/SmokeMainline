// SPDX-License-Identifier: GPL-2.0-only
#include "restart.hpp"
#include "../core/paths.hpp"
#include "app.hpp"

// systemctl writes /run/systemd/reboot-param itself for RESTART2.
// Keep ordinary restarts on the unprivileged logind path.
static void restart(Destination destination) {
    std::vector<string> command{"/usr/bin/systemctl", "reboot"};
    if (destination != Destination::System)
        command = {"/usr/bin/pkexec", paths::reboot, destination == Destination::Recovery ? "recovery" : "bootloader"};
    auto failed = [] { app::message(_("reboot.failed")); };
    bool started = app::run(command, [failed](int status) {
        if (!status) app::set_busy(true); // The session is about to end.
        else if (status != int(UpdateIssue::cancelled)) failed();
    });
    if (!started) failed();
}

void confirm_restart(Destination destination) {
    if (app::busy()) return;
    auto title = destination == Destination::Recovery ? _("reboot.recovery") :
                 destination == Destination::Fastboot ? _("reboot.fastboot") : _("reboot.system");
    auto text = destination == Destination::System ? _("reboot.confirm") : _("reboot.confirm_mode");
    app::ask(title, text, _("reboot.action"), ADW_RESPONSE_SUGGESTED, [destination] { restart(destination); });
}

GtkWidget *restart_button() {
    auto menu = GTK_MENU_BUTTON(gtk_menu_button_new());
    gtk_menu_button_set_icon_name(menu, "system-reboot-symbolic");
    gtk_widget_set_tooltip_text(GTK_WIDGET(menu), _("reboot.action"));
    auto popover = gtk_popover_new();
    auto list = box(GTK_ORIENTATION_VERTICAL, 4);
    auto entry = [=](Destination destination, const char *title) {
        auto row = button(title, [=] {
            gtk_menu_button_popdown(menu);
            confirm_restart(destination);
        });
        gtk_widget_add_css_class(row, "flat");
        add(list, row);
    };
    entry(Destination::System, _("reboot.system"));
    entry(Destination::Recovery, _("reboot.recovery"));
    entry(Destination::Fastboot, _("reboot.fastboot"));
    gtk_popover_set_child(GTK_POPOVER(popover), list);
    gtk_menu_button_set_popover(menu, popover);
    app::on_change([menu] { gtk_widget_set_sensitive(GTK_WIDGET(menu), !app::busy()); });
    return GTK_WIDGET(menu);
}
