// SPDX-License-Identifier: GPL-2.0-only
#include "kernels.hpp"
#include "../core/status.hpp"
#include "app.hpp"

static GtkWidget *page, *note;
static std::vector<GtkWidget *> actions; // The buttons of every kernel.

static void refresh_actions() {
    for (auto item : actions) gtk_widget_set_sensitive(item, !app::busy());
}

// One line of the list published by the helper, see k0::Inventory.
struct InstalledKernel {
    string folder, release, hash;
    bool running, selected, emergency, previous, selectable, removable;

    string version() const {
        auto text = display_version("kernel", release);
        if (folder.rfind("dev-", 0) == 0) return text + " · " + folder;
        if (folder.rfind("kernel-", 0) == 0) return display_version("kernel", release, folder.substr(7));
        return text;
    }
    string description() const {
        string text;
        auto tag = [&](bool applies, const char *name) {
            if (applies) text += (text.empty() ? "" : " · ") + string(name);
        };
        tag(running, _("kernels.running"));
        tag(selected, _("kernels.next"));
        tag(previous && !running, _("kernels.previous"));
        tag(emergency, _("kernels.emergency"));
        tag(text.empty(), selectable ? _("kernels.installed") : _("kernels.no_plan"));
        return text;
    }
};
static std::istream &operator>>(std::istream &in, InstalledKernel &k) {
    return in >> k.folder >> k.release >> k.hash >> k.running >> k.selected >> k.emergency
              >> k.previous >> k.selectable >> k.removable;
}

static void change(const string &plan, const InstalledKernel &kernel, bool remove) {
    if (app::busy()) return;
    app::ask(kernel.version().c_str(), remove ? _("kernels.remove_confirm") : _("kernels.select_confirm"),
             remove ? _("kernels.remove") : _("kernels.select"),
             remove ? ADW_RESPONSE_DESTRUCTIVE : ADW_RESPONSE_SUGGESTED, [=] {
        bool started = app::run({"/usr/bin/pkexec", paths::helper, remove ? "remove-kernel" : "select-kernel",
                                 plan, kernel.hash}, [](int status) {
            list_kernels();
            if (status && status != int(UpdateIssue::cancelled)) set(note, _("kernels.failed"));
        });
        set(note, started ? _("kernels.checking") : _("updates.launch_error"));
    });
}

static GtkWidget *kernel_card(const string &plan, const InstalledKernel &kernel) {
    auto item = card(GTK_ORIENTATION_VERTICAL, 8);
    add(item, caption(kernel.version(), "heading"));
    add(item, caption(kernel.description(), "dim-label"));
    if (!kernel.selectable && !kernel.removable) return item;
    auto buttons = box(GTK_ORIENTATION_HORIZONTAL, 8);
    if (kernel.selectable) add(buttons, button(_("kernels.select"), [=] { change(plan, kernel, false); }));
    if (kernel.removable) {
        auto remove = button(_("kernels.remove"), [=] { change(plan, kernel, true); });
        gtk_widget_add_css_class(remove, "error");
        add(buttons, remove);
    }
    actions.push_back(buttons);
    add(item, buttons);
    return item;
}

static const char *explain_missing_list() {
    LoaderStatus loader;
    if (loader.state == "plain") return _("kernels.plain");
    if (loader.state == "diagnostic") return _("loader.diagnostic");
    return loader.reason == "embedded" ? _("loader.embedded") : _("kernels.unavailable");
}

void list_kernels() {
    actions.clear();
    clear(page);
    add(page, caption(_("tab.kernels"), "title-1"));
    note = caption({}, "dim-label");
    add(page, note);
    std::ifstream input(paths::k0_kernels);
    string plan;
    unsigned invalid;
    if (!(input >> plan >> invalid)) {
        set(note, explain_missing_list());
        add(page, caption(line("/proc/sys/kernel/osrelease"), "heading"));
        return;
    }
    bool changed = false;
    for (InstalledKernel kernel; input >> kernel;) {
        changed |= kernel.running != kernel.selected;
        add(page, kernel_card(plan, kernel));
    }
    refresh_actions();
    set(note, invalid ? _("kernels.invalid") : changed ? _("kernels.restart") : _("kernels.description"));
}

GtkWidget *kernels_page() {
    app::on_change(refresh_actions);
    return page = box(GTK_ORIENTATION_VERTICAL, 12);
}
