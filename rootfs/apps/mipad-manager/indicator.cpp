// SPDX-License-Identifier: GPL-2.0-only
// This process only watches the cache and owns a session-bus indicator.
#include "common.hpp"
#include <iostream>

constexpr auto object = "/StatusNotifierItem";
constexpr auto iface = "org.kde.StatusNotifierItem";
constexpr auto watcher = "org.kde.StatusNotifierWatcher";
constexpr auto notify = "org.freedesktop.Notifications";
constexpr auto notification_path = "/org/freedesktop/Notifications";
constexpr auto menu = "/Menu";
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
</interface>
<interface name="com.canonical.dbusmenu">
 <property name="Version" type="u" access="read"/>
 <property name="TextDirection" type="s" access="read"/>
 <property name="Status" type="s" access="read"/>
 <property name="IconThemePath" type="as" access="read"/>
 <method name="GetLayout">
  <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
  <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
 </method>
 <method name="GetGroupProperties">
  <arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{sv})" direction="out"/>
 </method>
 <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
 <method name="Event">
  <arg type="i" direction="in"/><arg type="s" direction="in"/>
  <arg type="v" direction="in"/><arg type="u" direction="in"/>
 </method>
</interface></node>)XML";

static void open_updates() {
    g_spawn_command_line_async("/usr/bin/mipad-manager --updates", nullptr);
}

// GNOME AppIndicator waits for a live DBusMenu before showing the icon.
static GVariant *properties(int id) {
    GVariantBuilder b;
    g_variant_builder_init(&b, G_VARIANT_TYPE_VARDICT);
    if (id == 0)
        g_variant_builder_add(&b, "{sv}", "children-display", g_variant_new_string("submenu"));
    else
        g_variant_builder_add(&b, "{sv}", "label", g_variant_new_string(_("action.open_updates")));
    return g_variant_builder_end(&b);
}
static void menu_call(GDBusConnection *, const gchar *, const gchar *, const gchar *,
                      const gchar *method, GVariant *args, GDBusMethodInvocation *call, gpointer) {
    GVariant *result = nullptr;
    if (g_str_equal(method, "GetLayout")) {
        gint parent, depth;
        g_variant_get_child(args, 0, "i", &parent);
        g_variant_get_child(args, 1, "i", &depth);
        GVariantBuilder children;
        g_variant_builder_init(&children, G_VARIANT_TYPE("av"));
        if (parent == 0 && depth != 0)
            g_variant_builder_add(&children, "v", g_variant_new("(i@a{sv}av)", 1, properties(1), nullptr));
        result = g_variant_new("(u(i@a{sv}av))", 1u, parent, properties(parent), &children);
    } else if (g_str_equal(method, "GetGroupProperties")) {
        GVariantBuilder items;
        g_variant_builder_init(&items, G_VARIANT_TYPE("a(ia{sv})"));
        g_autoptr(GVariant) ids = g_variant_get_child_value(args, 0);
        GVariantIter iter;
        gint id;
        if (!g_variant_iter_init(&iter, ids)) {
            for (int i = 0; i <= 1; ++i)
                g_variant_builder_add(&items, "(i@a{sv})", i, properties(i));
        }
        while (g_variant_iter_next(&iter, "i", &id))
            if (id == 0 || id == 1) g_variant_builder_add(&items, "(i@a{sv})", id, properties(id));
        result = g_variant_new("(a(ia{sv}))", &items);
    } else if (g_str_equal(method, "AboutToShow")) {
        result = g_variant_new("(b)", false);
    } else if (g_str_equal(method, "Event")) {
        gint id;
        const char *event;
        g_variant_get_child(args, 0, "i", &id);
        g_variant_get_child(args, 1, "&s", &event);
        if (id == 1 && g_str_equal(event, "clicked")) open_updates();
    }
    g_dbus_method_invocation_return_value(call, result);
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
        if (g_str_equal(key, "Menu")) return g_variant_new_object_path(menu);
        return g_variant_new_string(icon_name.c_str());
    };
    table.method_call = [](GDBusConnection *, const gchar *, const gchar *, const gchar *,
                            const gchar *, GVariant *, GDBusMethodInvocation *call, gpointer) {
        open_updates();
        g_dbus_method_invocation_return_value(call, nullptr);
    };
    GDBusInterfaceVTable actions{};
    actions.method_call = menu_call;
    actions.get_property = [](GDBusConnection *, const gchar *, const gchar *, const gchar *,
                              const gchar *key, GError **, gpointer) -> GVariant * {
        if (g_str_equal(key, "Version")) return g_variant_new_uint32(4);
        if (g_str_equal(key, "TextDirection")) return g_variant_new_string("ltr");
        if (g_str_equal(key, "Status")) return g_variant_new_string("normal");
        return g_variant_new_strv(nullptr, 0);
    };
    if (!g_dbus_connection_register_object(bus, menu, info->interfaces[1], &actions, nullptr, nullptr, nullptr) ||
        !g_dbus_connection_register_object(bus, object, info->interfaces[0], &table, nullptr, nullptr, nullptr))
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
