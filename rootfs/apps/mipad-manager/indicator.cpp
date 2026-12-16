// SPDX-License-Identifier: GPL-2.0-only
// This process only watches the cache and owns a session-bus indicator.
#include "common.hpp"
#include <iostream>

constexpr auto object = "/StatusNotifierItem";
constexpr auto iface = "org.kde.StatusNotifierItem";
constexpr auto watcher = "org.kde.StatusNotifierWatcher";
constexpr auto notify = "org.freedesktop.Notifications";
constexpr auto notification_path = "/org/freedesktop/Notifications";
static GDBusConnection *bus;
static string icon_name = app_id;
static guint notification;
static const char xml[] = R"XML(
<node><interface name="org.kde.StatusNotifierItem">
 <property name="Category" type="s" access="read"/>
 <property name="Id" type="s" access="read"/>
 <property name="Title" type="s" access="read"/>
 <property name="Status" type="s" access="read"/>
 <property name="IconName" type="s" access="read"/>
 <property name="ItemIsMenu" type="b" access="read"/>
 <property name="Menu" type="o" access="read"/>
 <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
 <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
 <signal name="NewIcon"/>
</interface></node>)XML";

static void open_updates() {
    g_spawn_command_line_async("/usr/bin/mipad-manager --updates", nullptr);
}
static void refresh() {
    string releases, names;
    bool complete = true;
    for (auto id : components) {
        auto s = status(id);
        if (s.available()) {
            releases += string(id) + "-" + std::to_string(s.sequence) + " ";
            if (!names.empty()) names += ", ";
            names += label(id);
        } else if (s.state != "current") complete = false;
    }
    string next = string(app_id) + (names.empty() ? "" : "-update");
    if (icon_name != next) {
        icon_name = next;
        g_dbus_connection_emit_signal(bus, nullptr, object, iface, "NewIcon", nullptr, nullptr);
    }
    auto seen = cache() / "notified";
    if (names.empty()) {
        if (complete) {
            save(seen, "");
            if (notification) {
                g_dbus_connection_call(bus, notify, notification_path, notify, "CloseNotification",
                    g_variant_new("(u)", notification), nullptr, G_DBUS_CALL_FLAGS_NONE, 3000,
                    nullptr, nullptr, nullptr);
                notification = 0;
            }
        }
        return;
    }
    if (line(seen) == releases) return;
    const char *actions[] = {"default", _("action.open_updates"), nullptr};
    GVariantBuilder hints;
    g_variant_builder_init(&hints, G_VARIANT_TYPE_VARDICT);
    g_variant_builder_add(&hints, "{sv}", "desktop-entry", g_variant_new_string(app_id));
    g_autoptr(GVariant) result = g_dbus_connection_call_sync(bus, notify, notification_path, notify,
        "Notify", g_variant_new("(susss^asa{sv}i)", _("app.name"), notification, app_id,
            _("updates.available"), names.c_str(), actions, &hints, -1), G_VARIANT_TYPE("(u)"),
        G_DBUS_CALL_FLAGS_NONE, 3000, nullptr, nullptr);
    if (result) {
        g_variant_get(result, "(u)", &notification);
        save(seen, releases);
    }
}
int main() {
    language();
    bus = g_bus_get_sync(G_BUS_TYPE_SESSION, nullptr, nullptr);
    if (!bus) return 1;
    auto info = g_dbus_node_info_new_for_xml(xml, nullptr);
    GDBusInterfaceVTable table{};
    table.get_property = [](GDBusConnection *, const gchar *, const gchar *, const gchar *,
                            const gchar *key, GError **, gpointer) -> GVariant * {
        if (g_str_equal(key, "Category")) return g_variant_new_string("SystemServices");
        if (g_str_equal(key, "Id")) return g_variant_new_string(app_id);
        if (g_str_equal(key, "Title")) return g_variant_new_string(_("app.name"));
        if (g_str_equal(key, "Status")) return g_variant_new_string("Active");
        if (g_str_equal(key, "ItemIsMenu")) return g_variant_new_boolean(false);
        if (g_str_equal(key, "Menu")) return g_variant_new_object_path("/NO_DBUSMENU");
        return g_variant_new_string(icon_name.c_str());
    };
    table.method_call = [](GDBusConnection *, const gchar *, const gchar *, const gchar *,
                            const gchar *, GVariant *, GDBusMethodInvocation *call, gpointer) {
        open_updates();
        g_dbus_method_invocation_return_value(call, nullptr);
    };
    if (!g_dbus_connection_register_object(bus, object, info->interfaces[0], &table, nullptr, nullptr, nullptr))
        return 1;
    g_bus_watch_name_on_connection(bus, watcher, G_BUS_NAME_WATCHER_FLAGS_NONE,
        [](GDBusConnection *, const gchar *, const gchar *, gpointer) {
            g_dbus_connection_call(bus, watcher, "/StatusNotifierWatcher", watcher,
                "RegisterStatusNotifierItem", g_variant_new("(s)", object), nullptr,
                G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, nullptr, nullptr);
        }, nullptr, nullptr, nullptr);
    g_dbus_connection_signal_subscribe(bus, notify, notify, "ActionInvoked", notification_path, nullptr,
        G_DBUS_SIGNAL_FLAGS_NONE, [](GDBusConnection *, const gchar *, const gchar *, const gchar *,
                                    const gchar *, GVariant *p, gpointer) {
            guint id;
            const char *action;
            g_variant_get(p, "(u&s)", &id, &action);
            if (id == notification && g_str_equal(action, "default")) open_updates();
        }, nullptr, nullptr);
    auto dir = g_file_new_for_path(cache().c_str());
    auto monitor = g_file_monitor_directory(dir, G_FILE_MONITOR_NONE, nullptr, nullptr);
    if (!monitor) return 1;
    g_signal_connect(monitor, "changed", G_CALLBACK(+[](GFileMonitor *, GFile *f, GFile *,
                                                      GFileMonitorEvent, gpointer) {
        g_autofree char *name = g_file_get_basename(f);
        if (g_str_equal(name, "checked")) refresh();
    }), nullptr);
    refresh();
    g_main_loop_run(g_main_loop_new(nullptr, false));
}
