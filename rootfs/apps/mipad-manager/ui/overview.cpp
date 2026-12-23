// SPDX-License-Identifier: GPL-2.0-only
#include "overview.hpp"
#include "../core/status.hpp"
#include "units.hpp"
#include "widgets.hpp"
#include <sys/statvfs.h>
#include <cmath>
#include <optional>

static GtkWidget *power_title, *current, *ram, *disk, *cpu, *cpu_temp, *gpu, *gpu_temp;
static GtkWidget *kernel_version, *mesa_version;

using Value = std::optional<long long>;

static Value number(const fs::path &path) {
    long long n;
    if (std::ifstream(path) >> n) return n;
    return {};
}

static Value sensor(const char *group, const string &key, const string &attr) {
    std::error_code ec;
    for (auto &entry : fs::directory_iterator(fs::path("/sys/class") / group, ec)) {
        auto path = entry.path();
        if (key == ".gpu" ? path.extension() == key : line(path / "type") == key)
            if (auto n = number(path / attr)) return n;
    }
    return {};
}

static string memory() {
    std::ifstream in("/proc/meminfo");
    string key, tail;
    long long kib;
    while (in >> key >> kib) {
        if (key == "MemAvailable:") return units(_("unit.gibibytes"), kib / 1048576., 2);
        std::getline(in, tail);
    }
    return _("common.unavailable");
}

static gboolean refresh(gpointer) {
    const auto amps = sensor("power_supply", "Battery", "current_now");
    int ma = amps ? std::lround(*amps / 1000.) : 0;
    set(power_title, ma > 0 ? _("battery.charging") : ma < 0 ? _("battery.discharging") : _("battery.title"));
    set(current, amps ? units(_("unit.milliamps"), std::abs(ma)) : _("common.unavailable"));
    auto khz = number("/sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq");
    auto hz = sensor("devfreq", ".gpu", "cur_freq");
    set(cpu, khz ? (*khz >= 1000000 ? units(_("unit.gigahertz"), *khz / 1e6, 2)
                                    : units(_("unit.megahertz"), *khz / 1e3)) : _("common.unavailable"));
    set(gpu, hz ? units(_("unit.megahertz"), *hz / 1e6) : _("common.unavailable"));
    auto temp = [](const char *name) {
        auto t = sensor("thermal", name, "temp");
        return t ? units(_("unit.celsius"), *t / 1000., 1) : _("common.unavailable");
    };
    set(cpu_temp, temp("cpu-thermal"));
    set(gpu_temp, temp("gpu-thermal"));
    set(ram, memory());
    struct statvfs v{};
    set(disk, statvfs("/", &v) ? _("common.unavailable") :
        units(_("unit.gibibytes"), double(v.f_bavail) * v.f_frsize / 1073741824., 2));
    return G_SOURCE_CONTINUE;
}

void poll_overview(bool visible) {
    static guint timer = 0;
    if (visible && !timer) {
        refresh(nullptr);
        timer = g_timeout_add_seconds(2, refresh, nullptr);
    } else if (!visible && timer) {
        g_source_remove(timer);
        timer = 0;
    }
}

void update_versions() {
    auto show = [](GtkWidget *label, const char *title, const string &version) {
        string text = title;
        text += ' ';
        text += version.empty() ? _("common.unavailable") : version;
        set(label, text);
    };
    show(kernel_version, _("device.kernel_name"), status("kernel").display("kernel", line("/proc/sys/kernel/osrelease")));
    auto mesa = status("mesa");
    show(mesa_version, _("device.mesa_name"), mesa.local.empty() ? string() : mesa.display("mesa", mesa.local));
}

static GtkWidget *tile(GtkWidget *grid, int i, const char *image, const char *title,
                       GtkWidget *&value, const string &subtitle) {
    auto cell = card(GTK_ORIENTATION_VERTICAL, 5);
    auto top = box(GTK_ORIENTATION_HORIZONTAL, 9);
    add(top, icon(image));
    add(top, caption(title, "heading"));
    add(cell, top);
    value = caption({}, "title-2");
    add(cell, value);
    auto small = caption(subtitle, "dim-label");
    add(cell, small);
    gtk_grid_attach(GTK_GRID(grid), cell, i % 2, i / 2, 1, 1);
    return small;
}

GtkWidget *overview_page() {
    auto page = box(GTK_ORIENTATION_VERTICAL, 13);
    auto model = line("/proc/device-tree/model");
    add(page, caption(model.empty() ? _("device.model") : model, "title-1"));
    g_autofree auto os = g_get_os_info(G_OS_INFO_KEY_PRETTY_NAME);
    string platform = string(_("device.soc")) + " · " + (os ? os : _("device.fallback_os"));
    add(page, caption(platform, "dim-label"));
    auto battery = card(GTK_ORIENTATION_HORIZONTAL, 10);
    add(battery, icon("battery-symbolic"));
    power_title = caption({}, "heading");
    gtk_widget_set_hexpand(power_title, true);
    add(battery, power_title);
    current = caption({}, "title-3");
    add(battery, current);
    add(page, battery);
    auto grid = gtk_grid_new();
    gtk_grid_set_column_homogeneous(GTK_GRID(grid), true);
    gtk_grid_set_column_spacing(GTK_GRID(grid), 12);
    gtk_grid_set_row_spacing(GTK_GRID(grid), 12);
    cpu_temp = tile(grid, 0, "system-run-symbolic", _("device.processor"), cpu, {});
    gpu_temp = tile(grid, 1, "video-display-symbolic", _("device.graphics"), gpu, {});
    tile(grid, 2, "computer-symbolic", _("device.memory"), ram, _("memory.available"));
    tile(grid, 3, "drive-harddisk-symbolic", _("device.storage"), disk, _("storage.free"));
    add(page, grid);
    auto group = ADW_PREFERENCES_GROUP(adw_preferences_group_new());
    adw_preferences_group_set_title(group, _("device.about"));
    auto info = [group](const char *title, string text) {
        auto row = adw_action_row_new();
        adw_preferences_row_set_title(ADW_PREFERENCES_ROW(row), title);
        auto version = caption(text, "dim-label");
        gtk_label_set_wrap(GTK_LABEL(version), false);
        adw_action_row_add_suffix(ADW_ACTION_ROW(row), version);
        adw_preferences_group_add(group, row);
        return version;
    };
    kernel_version = info(_("component.kernel"), {});
    mesa_version = info(_("device.graphics"), {});
    info(_("app.name"), MANAGER_VERSION);
    add(page, GTK_WIDGET(group));
    refresh(nullptr);
    update_versions();
    return page;
}
