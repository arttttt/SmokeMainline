// SPDX-License-Identifier: GPL-2.0-only
#include "../core/status.hpp"
#include "app.hpp"
#include "kernels.hpp"
#include "overview.hpp"
#include "restart.hpp"
#include "updates.hpp"
#include <clocale>

static AdwViewStack *stack;
static GFileMonitor *checks;

static bool visible(const char *page) {
    return app::window && g_str_equal(adw_view_stack_get_visible_child_name(stack), page);
}
static void update_polling() {
    poll_overview(app::window && gtk_window_is_active(app::window) && visible("overview"));
}

static void load_style() {
    g_autoptr(GtkCssProvider) css = gtk_css_provider_new();
    gtk_css_provider_load_from_string(css,
        ".reading {padding: 15px;} .padded {padding: 22px;}"
        "progressbar.download trough, progressbar.download progress {"
        "  min-height: 3px; border-radius: 0; }");
    gtk_style_context_add_provider_for_display(gtk_widget_get_display(GTK_WIDGET(app::window)),
        GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
}

static void attach(GtkWidget *child, const char *name, const char *title, const char *image) {
    auto clamp = adw_clamp_new();
    gtk_widget_add_css_class(clamp, "padded");
    adw_clamp_set_child(ADW_CLAMP(clamp), child);
    auto scroll = gtk_scrolled_window_new();
    gtk_scrolled_window_set_policy(GTK_SCROLLED_WINDOW(scroll), GTK_POLICY_NEVER, GTK_POLICY_AUTOMATIC);
    gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(scroll), clamp);
    adw_view_stack_add_titled_with_icon(stack, scroll, name, title, image);
}

static void create_window(GtkApplication *application) {
    auto window = app::window = GTK_WINDOW(adw_application_window_new(application));
    gtk_window_set_title(window, _("app.name"));
    gtk_window_set_default_size(window, 540, 690);
    load_style();
    stack = ADW_VIEW_STACK(adw_view_stack_new());
    attach(overview_page(), "overview", _("tab.overview"), "computer-symbolic");
    attach(updates_page(), "updates", _("tab.updates"), "folder-download-symbolic");
    attach(kernels_page(), "kernels", _("tab.kernels"), "drive-harddisk-symbolic");
    checks = watch_checks<refresh_updates>();

    auto header = adw_header_bar_new();
    adw_header_bar_pack_start(ADW_HEADER_BAR(header), restart_button());
    auto tabs = adw_view_switcher_new();
    adw_view_switcher_set_stack(ADW_VIEW_SWITCHER(tabs), stack);
    adw_header_bar_set_title_widget(ADW_HEADER_BAR(header), tabs);
    auto view = adw_toolbar_view_new();
    adw_toolbar_view_add_top_bar(ADW_TOOLBAR_VIEW(view), header);
    adw_toolbar_view_set_content(ADW_TOOLBAR_VIEW(view), GTK_WIDGET(stack));
    adw_application_window_set_content(ADW_APPLICATION_WINDOW(window), view);

    g_signal_connect(window, "notify::is-active", G_CALLBACK(update_polling), nullptr);
    g_signal_connect(stack, "notify::visible-child-name", G_CALLBACK(+[] {
        update_polling();
        if (visible("updates")) show_updates();
        if (visible("kernels")) list_kernels();
    }), nullptr);
    g_signal_connect(window, "close-request", G_CALLBACK(+[](GtkWindow *, gpointer) -> gboolean {
        if (app::busy()) return TRUE;
        g_clear_object(&checks);
        app::window = nullptr;
        update_polling();
        return FALSE;
    }), nullptr);
}

static void show(GtkApplication *application, bool open_updates) {
    if (!app::window) create_window(application);
    if (open_updates) {
        adw_view_stack_set_visible_child_name(stack, "updates");
        show_updates();
    }
    gtk_window_present(app::window);
}

int main(int argc, char **argv) {
    setlocale(LC_ALL, "");
    g_set_application_name(_("app.name"));
    auto app = adw_application_new(app_id, G_APPLICATION_HANDLES_COMMAND_LINE);
    g_application_add_main_option(G_APPLICATION(app), "updates", 0, G_OPTION_FLAG_NONE,
                                  G_OPTION_ARG_NONE, _("action.open_updates"), nullptr);
    g_signal_connect(app, "command-line", G_CALLBACK(+[](GApplication *a, GApplicationCommandLine *cmd, gpointer) -> int {
        auto dict = g_application_command_line_get_options_dict(cmd);
        show(GTK_APPLICATION(a), g_variant_dict_contains(dict, "updates"));
        return 0;
    }), nullptr);
    int rc = g_application_run(G_APPLICATION(app), argc, argv);
    g_object_unref(app);
    return rc;
}
