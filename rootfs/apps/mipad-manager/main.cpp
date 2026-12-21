// SPDX-License-Identifier: GPL-2.0-only
#include "common.hpp"
#include "k0_update.hpp"
#include <adwaita.h>
#include <sys/statvfs.h>
#include <sys/utsname.h>
#include <cmath>
#include <optional>
#include <algorithm>
#include <cstdio>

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
static string units(const char *format, double value, int precision = 0) {
    char text[64];
    snprintf(text, sizeof(text), "%.*f", precision, value);
    string result = format;
    auto place = result.find("%s");
    if (place != string::npos) result.replace(place, 2, text);
    return result;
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

static GtkWidget *power_title, *current, *ram, *disk, *cpu, *cpu_temp, *gpu, *gpu_temp;
static GtkWidget *kernel_version, *mesa_version;
static string running_kernel;
static GtkWindow *window;
static AdwViewStack *stack;
static GtkWidget *check_button, *headline, *note, *restart_menu;
static GtkWidget *buttons[component_count], *states[component_count], *local[component_count];
static GtkWidget *details[component_count], *notes[component_count];
static GtkWidget *progress[component_count];
static GDataInputStream *transfer;
static GFileMonitor *checks;
static long confirming[component_count];
static GtkWidget *loader_button, *loader_progress;
static bool busy = false;
static guint timer = 0;

static GtkWidget *caption(const string &value, const char *style) {
    auto item = gtk_label_new(value.c_str());
    gtk_widget_add_css_class(item, style);
    gtk_label_set_xalign(GTK_LABEL(item), 0);
    gtk_label_set_wrap(GTK_LABEL(item), true);
    return item;
}
static void set(GtkWidget *item, const string &value) {
    gtk_label_set_text(GTK_LABEL(item), value.c_str());
    if (item == note) gtk_widget_set_visible(item, !value.empty());
}
static GtkWidget *icon(const char *name) {
    auto img = gtk_image_new_from_icon_name(name);
    gtk_widget_add_css_class(img, "accent");
    gtk_image_set_pixel_size(GTK_IMAGE(img), 21);
    return img;
}
static GtkWidget *box(GtkOrientation orientation, int gap) {
    return gtk_box_new(orientation, gap);
}
static void add(GtkWidget *parent, GtkWidget *child) {
    gtk_box_append(GTK_BOX(parent), child);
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
static void schedule(GObject *, GParamSpec *, gpointer) {
    bool visible = window && gtk_window_is_active(window) &&
        string(adw_view_stack_get_visible_child_name(stack)) == "overview";
    if (visible && !timer) {
        refresh(nullptr);
        timer = g_timeout_add_seconds(2, refresh, nullptr);
    } else if (!visible && timer) {
        g_source_remove(timer);
        timer = 0;
    }
}

static GtkWidget *tile(GtkWidget *grid, int i, const char *image, const char *title,
                       GtkWidget *&value, const string &subtitle) {
    auto cell = box(GTK_ORIENTATION_VERTICAL, 5);
    gtk_widget_add_css_class(cell, "card");
    gtk_widget_add_css_class(cell, "reading");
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
static GtkWidget *overview() {
    auto page = box(GTK_ORIENTATION_VERTICAL, 13);
    auto model = line("/proc/device-tree/model");
    add(page, caption(model.empty() ? _("device.model") : model, "title-1"));
    g_autofree auto os = g_get_os_info(G_OS_INFO_KEY_PRETTY_NAME);
    string platform = string(_("device.soc")) + " · " + (os ? os : _("device.fallback_os"));
    add(page, caption(platform, "dim-label"));
    auto battery = box(GTK_ORIENTATION_HORIZONTAL, 10);
    gtk_widget_add_css_class(battery, "card");
    gtk_widget_add_css_class(battery, "reading");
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
    struct utsname kernel{};
    uname(&kernel);
    running_kernel = kernel.release;
    kernel_version = info(_("component.kernel"), {});
    mesa_version = info(_("device.graphics"), {});
    info(_("app.name"), MANAGER_VERSION);
    add(page, GTK_WIDGET(group));
    refresh(nullptr);
    return page;
}

static string loader_description();

static void display_status() {
    int available = 0;
    bool unknown = false, failed = false;
    for (int i = 0; i < component_count; ++i) {
        auto s = status(components[i]);
        available += s.available();
        failed |= s.state == "error";
        unknown |= s.state == "unknown";
        const char *description = s.available() ? _("status.available") :
            s.state == "no-loader" ? _("loader.no_package") :
            s.state == "current" ? _("status.current") :
            s.state == "development" ? _("status.development") :
            s.state == "restricted" ? _("status.restricted") :
            s.state == "no-working-kit" ? _("status.no_working_kit") :
            s.state == "error" ? _("status.failed") : _("status.unknown");
        auto version = s.local.empty() ? string(_("common.unavailable")) : s.display(components[i], s.local);
        if (i == 0 || i == 1) {
            auto name = i == 0 ? _("device.kernel_name") : _("device.mesa_name");
            auto running = i == 0 ? s.display("kernel", running_kernel) : version;
            auto text = string(name) + " " + running;
            set(i == 0 ? kernel_version : mesa_version, text);
        }
        bool first = s.local == absent;
        auto current = first ? string(_("status.not_installed")) : string(_("status.installed")) + "  " + version;
        gtk_button_set_label(GTK_BUTTON(buttons[i]), first ? _("action.install") : _("action.update"));
        auto target = s.available() ? string(description) + "  " + s.target(components[i]) : string(description);
        if (string(components[i]) == "k0") {
            current = loader_description();
            auto boot = LoaderStatus();
            gtk_widget_set_visible(loader_button, boot.initial() || boot.installed());
            gtk_button_set_label(GTK_BUTTON(loader_button), boot.retry() ?
                                 _("loader.resume_action") : _("loader.file"));
            gtk_widget_set_visible(states[i], boot.eligible());
        }
        set(local[i], current);
        set(states[i], target);
        if (s.available()) gtk_widget_add_css_class(states[i], "accent");
        else gtk_widget_remove_css_class(states[i], "accent");
        if (s.changes.empty()) gtk_expander_set_expanded(GTK_EXPANDER(details[i]), false);
        gtk_widget_set_visible(details[i], !s.changes.empty());
        auto title = string(_("updates.changes"));
        if (!s.version.empty()) title += " · " + s.display(components[i], s.version);
        gtk_expander_set_label(GTK_EXPANDER(details[i]), title.c_str());
        auto body = s.actions.empty() ? s.changes : s.actions + "\n\n" + s.changes;
        set(notes[i], body);
        gtk_widget_set_visible(buttons[i], s.available());
        gtk_widget_set_sensitive(buttons[i], !busy);
    }
    set(headline, available ? _("updates.available") : failed ? _("updates.failed")
        : unknown ? _("tab.updates") : _("status.current"));
    gtk_widget_set_sensitive(check_button, !busy);
    if (loader_button) gtk_widget_set_sensitive(loader_button, !busy);
    if (restart_menu) gtk_widget_set_sensitive(restart_menu, !busy);
}

static string install_error(UpdateIssue issue, const Battery &battery) {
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
    case UpdateIssue::k0_repair: return _("loader.repair");
    case UpdateIssue::k0_retry: return _("loader.retry");
    case UpdateIssue::k0_app: return _("loader.app");
    case UpdateIssue::k0_modules: return _("loader.modules");
    case UpdateIssue::k0_backup: return _("loader.backup");
    case UpdateIssue::k0_interrupted: return _("loader.interrupted");
    case UpdateIssue::k0_readonly: return _("loader.readonly");
    case UpdateIssue::boot_layout: return _("updates.boot_layout");
    case UpdateIssue::busy: return _("updates.busy");
    case UpdateIssue::reboot: return _("reboot.failed");
    case UpdateIssue::denied: return _("updates.denied");
    default: return _("updates.install_error");
    }
}
static void show_issue(UpdateIssue issue, const Battery &battery) {
    auto message = install_error(issue, battery);
    set(note, message);
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(_("updates.cannot_install"), message.c_str()));
    adw_alert_dialog_add_response(dialog, "close", _("action.close"));
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(window));
}

static void received(GObject *source, GAsyncResult *result, gpointer data) {
    g_autofree char *line = g_data_input_stream_read_line_finish(
        G_DATA_INPUT_STREAM(source), result, nullptr, nullptr);
    if (source != G_OBJECT(transfer) || !line) return;
    guint64 percent;
    if (g_ascii_string_to_unsigned(line, 10, 0, 100, &percent, nullptr))
        gtk_progress_bar_set_fraction(GTK_PROGRESS_BAR(data), percent / 100.);
    g_data_input_stream_read_line_async(transfer, G_PRIORITY_DEFAULT, nullptr, received, data);
}

static void offer_loader(const string &bytes, const string &expected);

static void finished(GObject *source, GAsyncResult *result, gpointer data) {
    auto task = G_SUBPROCESS(source);
    bool ok = g_subprocess_wait_check_finish(task, result, nullptr);
    int code = g_subprocess_get_if_exited(task) ? g_subprocess_get_exit_status(task) : 1;
    g_clear_object(&transfer);
    std::unique_ptr<FILE, decltype(&fclose)> download(
        static_cast<FILE *>(g_object_steal_data(source, "loader")), fclose);
    g_object_unref(task);
    if (!window) return;
    busy = false;
    gtk_window_set_deletable(window, true);
    int index = GPOINTER_TO_INT(data);
    if (index >= 0) gtk_widget_set_visible(progress[index], false);
    if (ok && index >= 0 && string(components[index]) == "manager") {
        g_spawn_command_line_async("systemctl --user restart mipad-indicator.service", nullptr);
        execl("/usr/bin/mipad-manager", "mipad-manager", "--updates", nullptr);
    }
    display_status();
    auto issue = static_cast<UpdateIssue>(code);
    if (index < 0) {
        gtk_button_set_label(GTK_BUTTON(check_button), _("action.check"));
        if (ok) set(note, {});
        else if (code == 1 || issue == UpdateIssue::download) set(note, _("updates.network_error"));
        else set(note, install_error(issue, read_battery()));
    } else if (!ok) {
        if (issue == UpdateIssue::cancelled) set(note, _("updates.cancelled"));
        else show_issue(issue, read_battery());
    } else if (download) {
        auto release = status("k0");
        if (!release.available() || release.sequence != confirming[index]) {
            set(note, _("updates.changed"));
            return;
        }
        try {
            rewind(download.get());
            string bytes(k0::install_limit + 1, 0);
            bytes.resize(fread(bytes.data(), 1, bytes.size(), download.get()));
            k0::check(feof(download.get()) && !ferror(download.get()), "loader size");
            offer_loader(bytes, release.version);
        } catch (const std::exception &) {
            set(note, _("loader.invalid"));
        }
    } else {
        set(note, _("updates.restarting"));
    }
}
static void run(int index) {
    if (busy) return;
    GSubprocess *task;
    if (index < 0)
        task = g_subprocess_new(G_SUBPROCESS_FLAGS_NONE, nullptr, helper, "check", nullptr);
    else {
        auto s = status(components[index]);
        if (!s.available() || s.sequence != confirming[index]) {
            display_status();
            set(note, _("updates.changed"));
            return;
        }
        g_autoptr(GSubprocessLauncher) launcher = g_subprocess_launcher_new(G_SUBPROCESS_FLAGS_STDOUT_PIPE);
        std::unique_ptr<FILE, decltype(&fclose)> download(nullptr, fclose);
        if (string(components[index]) == "k0") {
            download.reset(tmpfile());
            int fd = download ? dup(fileno(download.get())) : -1;
            if (fd < 0) { set(note, _("updates.launch_error")); return; }
            g_subprocess_launcher_take_fd(launcher, fd, 3);
        }
        task = g_subprocess_launcher_spawn(launcher, nullptr, helper, "fetch",
                                           components[index], std::to_string(s.sequence).c_str(), nullptr);
        if (task && download) g_object_set_data_full(G_OBJECT(task), "loader", download.release(),
            +[](gpointer data) { fclose(static_cast<FILE *>(data)); });
    }
    if (!task) { set(note, _("updates.launch_error")); return; }
    busy = true;
    gtk_window_set_deletable(window, false);
    set(note, {});
    if (index < 0) {
        gtk_button_set_label(GTK_BUTTON(check_button), _("updates.checking"));
    } else {
        transfer = g_data_input_stream_new(g_subprocess_get_stdout_pipe(task));
        gtk_progress_bar_set_fraction(GTK_PROGRESS_BAR(progress[index]), 0.);
        gtk_widget_set_visible(progress[index], true);
        g_data_input_stream_read_line_async(transfer, G_PRIORITY_DEFAULT, nullptr, received, progress[index]);
    }
    display_status();
    g_subprocess_wait_check_async(task, nullptr, finished, GINT_TO_POINTER(index));
}

static void confirm(GtkButton *, gpointer data) {
    int i = GPOINTER_TO_INT(data);
    auto s = status(components[i]);
    if (!s.available()) return;
    auto battery = read_battery();
    auto issue = readiness(battery);
    if (issue != UpdateIssue::none) {
        show_issue(issue, battery);
        return;
    }
    confirming[i] = s.sequence;
    // Confirm the verified k0 package after download, just like a local file.
    if (string(components[i]) == "k0") { run(i); return; }
    auto title = label(components[i]) + " · " + s.target(components[i]);
    string msg = string(components[i]) == "manager" ? _("updates.confirm_manager") : _("updates.confirm_system");
    if (working_kernel(components[i])) msg = _("updates.confirm_kernel");
    if (!s.actions.empty()) msg = s.actions + "\n\n" + msg;
    auto d = ADW_ALERT_DIALOG(adw_alert_dialog_new(title.c_str(), msg.c_str()));
    auto action = s.local == absent ? _("action.install") : _("action.update");
    adw_alert_dialog_add_responses(d, "cancel", _("action.cancel"), "update", action, nullptr);
    adw_alert_dialog_set_response_appearance(d, "update", ADW_RESPONSE_SUGGESTED);
    adw_alert_dialog_set_close_response(d, "cancel");
    g_signal_connect(d, "response", G_CALLBACK(+[](AdwAlertDialog *, const char *id, gpointer index) {
        if (g_str_equal(id, "update")) run(GPOINTER_TO_INT(index));
    }), data);
    adw_dialog_present(ADW_DIALOG(d), GTK_WIDGET(window));
}
static void show_updates() {
    display_status();
    for (auto id : components)
        if (status(id).state == "unknown") { run(-1); break; }
}

enum class Destination { System, Recovery, Fastboot };
static void confirm_restart(GtkButton *, gpointer);
static void submit_loader(GBytes *bytes, const char *approval = nullptr);

static void loader_action(UpdateIssue issue, GBytes *bytes, GBytes *out) {
    auto message = install_error(issue, read_battery());
    set(note, message);
    auto prompt = ADW_ALERT_DIALOG(adw_alert_dialog_new(_("loader.title"), message.c_str()));
    adw_alert_dialog_add_response(prompt, "cancel", _("action.cancel"));
    adw_alert_dialog_set_default_response(prompt, "cancel");
    adw_alert_dialog_set_close_response(prompt, "cancel");
    if (issue == UpdateIssue::k0_layout || issue == UpdateIssue::k0_interrupted ||
        issue == UpdateIssue::k0_app) {
        adw_alert_dialog_add_response(prompt, "recovery", _("reboot.recovery"));
        adw_alert_dialog_add_response(prompt, "retry", _("loader.recheck"));
    } else {
        const char *prefix = issue == UpdateIssue::k0_erase ? "erase-" :
                             issue == UpdateIssue::k0_repair ? "repair-" : "retry-";
        gsize length = 0;
        auto raw = out ? static_cast<const char *>(g_bytes_get_data(out, &length)) : nullptr;
        if (raw && length == strlen(prefix) + 64 && !memcmp(raw, prefix, strlen(prefix)) &&
            std::all_of(raw + strlen(prefix), raw + length, [](char c) { return g_ascii_isxdigit(c); })) {
            g_object_set_data_full(G_OBJECT(prompt), "approval", g_strndup(raw, length), g_free);
            auto action = issue == UpdateIssue::k0_erase ? _("loader.erase_action") :
                          issue == UpdateIssue::k0_repair ? _("loader.repair_action") : _("loader.retry_action");
            adw_alert_dialog_add_response(prompt, "prepare", action);
            if (issue != UpdateIssue::k0_retry)
                adw_alert_dialog_set_response_appearance(prompt, "prepare", ADW_RESPONSE_DESTRUCTIVE);
        }
    }
    g_object_set_data_full(G_OBJECT(prompt), "package", g_bytes_ref(bytes),
                           +[](gpointer data) { g_bytes_unref(static_cast<GBytes *>(data)); });
    g_signal_connect(prompt, "response", G_CALLBACK(+[](AdwAlertDialog *d, const char *id, gpointer) {
        auto file = static_cast<GBytes *>(g_object_get_data(G_OBJECT(d), "package"));
        if (g_str_equal(id, "prepare"))
            submit_loader(file, static_cast<const char *>(g_object_get_data(G_OBJECT(d), "approval")));
        if (g_str_equal(id, "retry")) submit_loader(file);
        if (g_str_equal(id, "recovery")) confirm_restart(nullptr, GINT_TO_POINTER(int(Destination::Recovery)));
    }), nullptr);
    adw_dialog_present(ADW_DIALOG(prompt), GTK_WIDGET(window));
}

static void submit_loader(GBytes *bytes, const char *approval) {
    if (busy) return;
    auto flags = GSubprocessFlags(G_SUBPROCESS_FLAGS_STDIN_PIPE | G_SUBPROCESS_FLAGS_STDOUT_PIPE);
    auto task = g_subprocess_new(flags, nullptr, "/usr/bin/pkexec", helper, "stage-k0", approval, nullptr);
    if (!task) { set(note, _("updates.launch_error")); return; }
    busy = true;
    gtk_window_set_deletable(window, false);
    display_status();
    set(note, _("loader.checking"));
    gtk_widget_set_visible(loader_progress, true);
    auto timer = g_timeout_add(110, +[](gpointer data) -> gboolean {
        if (!window) return G_SOURCE_CONTINUE;
        gtk_progress_bar_pulse(GTK_PROGRESS_BAR(data));
        return G_SOURCE_CONTINUE;
    }, loader_progress);
    g_object_set_data(G_OBJECT(task), "pulse", GUINT_TO_POINTER(timer));
    g_subprocess_communicate_async(task, bytes, nullptr,
        +[](GObject *object, GAsyncResult *result, gpointer data) {
            g_autoptr(GBytes) file = static_cast<GBytes *>(data);
            g_autoptr(GBytes) out = nullptr;
            auto process = G_SUBPROCESS(object);
            bool ok = g_subprocess_communicate_finish(process, result, &out, nullptr, nullptr);
            if (!ok) g_subprocess_wait(process, nullptr, nullptr);
            int code = g_subprocess_get_if_exited(process) ? g_subprocess_get_exit_status(process) : 1;
            g_source_remove(GPOINTER_TO_UINT(g_object_get_data(object, "pulse")));
            g_object_unref(process);
            if (!window) return;
            gtk_widget_set_visible(loader_progress, false);
            busy = false;
            gtk_window_set_deletable(window, true);
            display_status();
            auto issue = static_cast<UpdateIssue>(code);
            if (ok && !code) set(note, _("updates.restarting"));
            else if (code == 126) set(note, _("updates.cancelled"));
            else if (k0::Replacement::accepts(k0::View(
                         static_cast<const char *>(g_bytes_get_data(file, nullptr)), g_bytes_get_size(file))))
                show_issue(issue, read_battery());
            else if (issue == UpdateIssue::k0_layout || issue == UpdateIssue::k0_interrupted ||
                     issue == UpdateIssue::k0_app || issue == UpdateIssue::k0_erase ||
                     issue == UpdateIssue::k0_repair || issue == UpdateIssue::k0_retry)
                loader_action(issue, file, out);
            else show_issue(issue, read_battery());
        }, g_bytes_ref(bytes));
}

static void offer_loader(const string &bytes, const string &expected) {
    LoaderStatus status;
    bool update = k0::Replacement::accepts(bytes) || k0::Loader::accepts(bytes);
    string title;
    if (update != status.installed() || (!expected.empty() && !status.eligible())) {
        show_issue(UpdateIssue::k0_incompatible, read_battery());
        return;
    }
    if (k0::Loader::accepts(bytes)) {
        k0::Loader package(bytes, k0::release_key());
        if (!status.eligible() || status.key != k0::hex(k0::digest(package.key)) ||
            status.version == package.version || (!expected.empty() && package.version != expected)) {
            show_issue(UpdateIssue::k0_incompatible, read_battery());
            return;
        }
        title = status.version + " → " + package.version;
    } else if (update) {
        k0::Replacement package(bytes, k0::release_key());
        if (!expected.empty() || package.dev != (status.state == "development") ||
            status.image != k0::hex(package.source) || status.key != k0::hex(k0::digest(package.key)) ||
            (status.version != "-" && status.version != package.from)) {
            show_issue(UpdateIssue::k0_incompatible, read_battery());
            return;
        }
        title = package.from + " → " + package.to;
    } else {
        k0::First package(bytes, k0::release_key());
        if ((!expected.empty() && package.version != expected) || !status.initial() || status.image != k0::hex(package.source) ||
            package.slot().release != running_kernel) {
            show_issue(UpdateIssue::k0_kernel, read_battery());
            return;
        }
        title = string(_("loader.install")) + " " + package.version;
    }
    auto issue = readiness(read_battery());
    if (issue != UpdateIssue::none) { show_issue(issue, read_battery()); return; }
    auto body = update ? _("loader.update_confirm") : _("loader.confirm");
    auto prompt = ADW_ALERT_DIALOG(adw_alert_dialog_new(title.c_str(), body));
    adw_alert_dialog_add_responses(prompt, "cancel", _("action.cancel"),
                                   "install", update ? _("action.update") : _("action.install"), nullptr);
    adw_alert_dialog_set_close_response(prompt, "cancel");
    adw_alert_dialog_set_default_response(prompt, "cancel");
    g_object_set_data_full(G_OBJECT(prompt), "package", g_bytes_new(bytes.data(), bytes.size()),
                           +[](gpointer data) { g_bytes_unref(static_cast<GBytes *>(data)); });
    g_signal_connect(prompt, "response", G_CALLBACK(+[](AdwAlertDialog *d, const char *id, gpointer) {
        if (g_str_equal(id, "install"))
            submit_loader(static_cast<GBytes *>(g_object_get_data(G_OBJECT(d), "package")));
    }), nullptr);
    adw_dialog_present(ADW_DIALOG(prompt), GTK_WIDGET(window));
}

static void choose_loader(GtkButton *, gpointer) {
    if (busy) return;
    auto dialog = gtk_file_dialog_new();
    gtk_file_dialog_set_title(dialog, _("loader.choose"));
    auto filter = gtk_file_filter_new();
    gtk_file_filter_add_pattern(filter, "*.k0");
    gtk_file_dialog_set_default_filter(dialog, filter);
    g_object_unref(filter);
    gtk_file_dialog_open(dialog, window, nullptr, +[](GObject *obj, GAsyncResult *result, gpointer) {
        g_autoptr(GFile) file = gtk_file_dialog_open_finish(GTK_FILE_DIALOG(obj), result, nullptr);
        if (!file || !window || busy) return;
        g_autofree char *path = g_file_get_path(file);
        try {
            k0::check(path, "local file required");
            auto bytes = k0::read_file(path, k0::install_limit);
            offer_loader(bytes, {});
        } catch (const std::exception &) {
            set(note, _("loader.invalid"));
        }
    }, nullptr);
    g_object_unref(dialog);
}

static GtkWidget *kernel_page, *kernel_note;
static void list_kernels();

static void kernel_finished(GObject *source, GAsyncResult *result, gpointer) {
    auto task = G_SUBPROCESS(source);
    bool exited = g_subprocess_wait_finish(task, result, nullptr) && g_subprocess_get_if_exited(task);
    int status = exited ? g_subprocess_get_exit_status(task) : -1;
    g_object_unref(task);
    busy = false;
    gtk_window_set_deletable(window, true);
    display_status();
    list_kernels();
    if (status && status != 126) set(kernel_note, _("kernels.failed"));
}

static void kernel_confirm(GtkButton *button, gpointer) {
    if (busy) return;
    auto get = [button](const char *name) {
        return static_cast<const char *>(g_object_get_data(G_OBJECT(button), name));
    };
    bool remove = g_object_get_data(G_OBJECT(button), "remove") != nullptr;
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(get("version"),
        remove ? _("kernels.remove_confirm") : _("kernels.select_confirm")));
    adw_alert_dialog_add_responses(dialog, "cancel", _("action.cancel"), "apply",
        remove ? _("kernels.remove") : _("kernels.select"), nullptr);
    adw_alert_dialog_set_close_response(dialog, "cancel");
    adw_alert_dialog_set_default_response(dialog, "cancel");
    adw_alert_dialog_set_response_appearance(dialog, "apply",
        remove ? ADW_RESPONSE_DESTRUCTIVE : ADW_RESPONSE_SUGGESTED);
    if (remove) g_object_set_data(G_OBJECT(dialog), "remove", GINT_TO_POINTER(1));
    for (auto key : {"plan", "target"})
        g_object_set_data_full(G_OBJECT(dialog), key, g_strdup(get(key)), g_free);
    g_signal_connect(dialog, "response", G_CALLBACK(+[](AdwAlertDialog *d, const char *id, gpointer) {
        if (busy || !g_str_equal(id, "apply")) return;
        auto get = [d](const char *key) {
            return static_cast<const char *>(g_object_get_data(G_OBJECT(d), key));
        };
        auto task = g_subprocess_new(G_SUBPROCESS_FLAGS_NONE, nullptr, "/usr/bin/pkexec", helper,
            get("remove") ? "remove-kernel" : "select-kernel", get("plan"), get("target"), nullptr);
        if (!task) { set(kernel_note, _("updates.launch_error")); return; }
        busy = true;
        gtk_window_set_deletable(window, false);
        display_status();
        set(kernel_note, _("kernels.checking"));
        g_subprocess_wait_async(task, nullptr, kernel_finished, nullptr);
    }), nullptr);
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(window));
}

static void list_kernels() {
    while (auto child = gtk_widget_get_first_child(kernel_page))
        gtk_box_remove(GTK_BOX(kernel_page), child);
    add(kernel_page, caption(_("tab.kernels"), "title-1"));
    kernel_note = caption({}, "dim-label");
    add(kernel_page, kernel_note);
    std::ifstream input("/run/smoke/k0-kernels");
    string plan, folder, release, target;
    unsigned invalid;
    if (!(input >> plan >> invalid)) {
        auto state = LoaderStatus().state;
        auto explanation = state == "plain" ? _("kernels.plain") :
            state == "diagnostic" ? _("loader.diagnostic") :
            state == "embedded" ? _("loader.embedded") : _("kernels.unavailable");
        set(kernel_note, explanation);
        add(kernel_page, caption(running_kernel, "heading"));
        return;
    }
    bool running, selected, emergency, previous, selectable, removable;
    bool changed = false;
    while (input >> folder >> release >> target >> running >> selected >> emergency
                 >> previous >> selectable >> removable) {
        changed |= running != selected;
        auto card = box(GTK_ORIENTATION_VERTICAL, 8);
        gtk_widget_add_css_class(card, "card");
        gtk_widget_add_css_class(card, "reading");
        string version = display_version("kernel", release);
        if (folder.rfind("dev-", 0) == 0) version += " · " + folder;
        else if (folder.rfind("kernel-", 0) == 0)
            version = display_version("kernel", release, folder.substr(7));
        add(card, caption(version, "heading"));
        string state;
        auto tag = [&](const char *text) {
            if (!state.empty()) state += " · ";
            state += text;
        };
        if (running) tag(_("kernels.running"));
        if (selected) tag(_("kernels.next"));
        if (previous && !running) tag(_("kernels.previous"));
        if (emergency) tag(_("kernels.emergency"));
        if (state.empty()) tag(selectable ? _("kernels.installed") : _("kernels.no_plan"));
        add(card, caption(state, "dim-label"));
        if (selectable || removable) {
            auto actions = box(GTK_ORIENTATION_HORIZONTAL, 8);
            auto action = [&](bool remove) {
                auto button = gtk_button_new_with_label(remove ? _("kernels.remove") : _("kernels.select"));
                for (auto key : {"plan", "target", "version"})
                    g_object_set_data_full(G_OBJECT(button), key,
                        g_strdup(g_str_equal(key, "plan") ? plan.c_str() :
                                 g_str_equal(key, "target") ? target.c_str() : version.c_str()), g_free);
                if (remove) {
                    g_object_set_data(G_OBJECT(button), "remove", GINT_TO_POINTER(1));
                    gtk_widget_add_css_class(button, "error");
                }
                g_signal_connect(button, "clicked", G_CALLBACK(kernel_confirm), nullptr);
                add(actions, button);
            };
            if (selectable) action(false);
            if (removable) action(true);
            add(card, actions);
        }
        add(kernel_page, card);
    }
    set(kernel_note, invalid ? _("kernels.invalid") : changed ? _("kernels.restart") : _("kernels.description"));
}

static string loader_description() {
    LoaderStatus status;
    const auto &state = status.state;
    string message = _("loader.unknown");
    if (state == "retry") message = _("loader.resume");
    if (state == "plain") message = _("loader.plain");
    if (status.installed()) {
        message = state == "development" ? _("loader.dev") : _("loader.working");
        if (status.version != "-") message = status.version + " · " + message;
        if (status.result == "updated") message += string(" · ") + _("loader.updated");
        if (status.result == "failed")
            message += string(" · ") + install_error(static_cast<UpdateIssue>(status.error), read_battery());
    }
    if (state == "embedded") message = status.version + " · " + _("loader.embedded");
    if (state == "diagnostic") message = _("loader.diagnostic");
    if (state == "interrupted") message = _("loader.interrupted");
    if (state == "update-interrupted") message = _("loader.write");
    if (state == "error") message = install_error(static_cast<UpdateIssue>(status.error), read_battery());
    return message;
}

static GtkWidget *updates() {
    auto page = box(GTK_ORIENTATION_VERTICAL, 18);
    gtk_widget_set_valign(page, GTK_ALIGN_CENTER);
    auto img = icon("folder-download-symbolic");
    gtk_image_set_pixel_size(GTK_IMAGE(img), 42);
    add(page, img);
    headline = caption({}, "title-1");
    gtk_label_set_xalign(GTK_LABEL(headline), 0.5);
    add(page, headline);
    auto group = box(GTK_ORIENTATION_VERTICAL, 12);
    const char *icons[component_count] = {"system-run-symbolic", "video-display-symbolic",
        "preferences-system-symbolic", app_id, "drive-harddisk-symbolic"};
    for (int i = 0; i < component_count; ++i) {
        auto card = gtk_overlay_new();
        gtk_widget_add_css_class(card, "card");
        gtk_widget_set_overflow(card, GTK_OVERFLOW_HIDDEN);
        auto row = box(GTK_ORIENTATION_VERTICAL, 5);
        gtk_overlay_set_child(GTK_OVERLAY(card), row);
        gtk_widget_add_css_class(row, "reading");
        auto top = box(GTK_ORIENTATION_HORIZONTAL, 9);
        add(top, icon(icons[i]));
        auto name = caption(label(components[i]), "heading");
        gtk_widget_set_hexpand(name, true);
        add(top, name);
        if (string(components[i]) == "k0") {
            loader_button = gtk_button_new_with_label(_("loader.file"));
            g_signal_connect(loader_button, "clicked", G_CALLBACK(choose_loader), nullptr);
            add(top, loader_button);
        }
        auto button = buttons[i] = gtk_button_new_with_label(_("action.update"));
        gtk_widget_set_valign(button, GTK_ALIGN_CENTER);
        gtk_widget_add_css_class(button, "suggested-action");
        add(top, button);
        add(row, top);
        g_signal_connect(button, "clicked", G_CALLBACK(confirm), GINT_TO_POINTER(i));
        local[i] = caption({}, "dim-label");
        states[i] = caption({}, "body");
        notes[i] = caption({}, "body");
        for (auto item : {local[i], states[i], notes[i]}) {
            gtk_label_set_wrap_mode(GTK_LABEL(item), PANGO_WRAP_WORD_CHAR);
            gtk_label_set_max_width_chars(GTK_LABEL(item), 52);
        }
        add(row, local[i]);
        add(row, states[i]);
        auto details_row = details[i] = gtk_expander_new(nullptr);
        gtk_widget_set_margin_top(details_row, 5);
        gtk_widget_set_margin_top(notes[i], 8);
        gtk_expander_set_child(GTK_EXPANDER(details_row), notes[i]);
        add(row, details_row);
        auto bar = progress[i] = gtk_progress_bar_new();
        gtk_widget_set_valign(bar, GTK_ALIGN_END);
        gtk_widget_add_css_class(bar, "download");
        gtk_widget_set_visible(bar, false);
        gtk_overlay_add_overlay(GTK_OVERLAY(card), bar);
        if (string(components[i]) == "k0") loader_progress = bar;
        add(group, card);
    }
    add(page, group);
    check_button = gtk_button_new_with_label(_("action.check"));
    gtk_widget_add_css_class(check_button, "flat");
    gtk_widget_add_css_class(check_button, "accent");
    gtk_widget_set_halign(check_button, GTK_ALIGN_CENTER);
    g_signal_connect(check_button, "clicked", G_CALLBACK(+[](GtkButton *, gpointer) { run(-1); }), nullptr);
    add(page, check_button);
    note = caption({}, "dim-label");
    gtk_widget_set_visible(note, false);
    gtk_label_set_xalign(GTK_LABEL(note), 0.5);
    add(page, note);
    display_status();
    return page;
}
static void restart_error() {
    auto dialog = ADW_ALERT_DIALOG(adw_alert_dialog_new(_("reboot.failed"), nullptr));
    adw_alert_dialog_add_response(dialog, "close", _("action.close"));
    adw_dialog_present(ADW_DIALOG(dialog), GTK_WIDGET(window));
}
static void restart_finished(GObject *source, GAsyncResult *result, gpointer) {
    auto task = G_SUBPROCESS(source);
    bool exited = g_subprocess_wait_finish(task, result, nullptr) && g_subprocess_get_if_exited(task);
    int status = exited ? g_subprocess_get_exit_status(task) : -1;
    g_object_unref(task);
    if (status == 0) return;
    busy = false;
    gtk_window_set_deletable(window, true);
    display_status();
    if (status != 126) restart_error(); // pkexec returns 126 for a dismissed prompt.
}
static void confirm_restart(GtkButton *, gpointer data) {
    gtk_menu_button_popdown(GTK_MENU_BUTTON(restart_menu));
    if (busy) return;
    auto target = static_cast<Destination>(GPOINTER_TO_INT(data));
    auto title = target == Destination::Recovery ? _("reboot.recovery") :
                 target == Destination::Fastboot ? _("reboot.fastboot") : _("reboot.system");
    auto message = target == Destination::System ? _("reboot.confirm") : _("reboot.confirm_mode");
    auto d = ADW_ALERT_DIALOG(adw_alert_dialog_new(title, message));
    adw_alert_dialog_add_responses(d, "cancel", _("action.cancel"), "restart", _("reboot.action"), nullptr);
    adw_alert_dialog_set_close_response(d, "cancel");
    adw_alert_dialog_set_default_response(d, "cancel");
    adw_alert_dialog_set_response_appearance(d, "restart", ADW_RESPONSE_SUGGESTED);
    g_signal_connect(d, "response", G_CALLBACK(+[](AdwAlertDialog *, const char *id, gpointer value) {
        if (busy || !g_str_equal(id, "restart")) return;
        auto dest = static_cast<Destination>(GPOINTER_TO_INT(value));
        const char *arg = dest == Destination::Recovery ? "--reboot-argument=recovery" :
                          dest == Destination::Fastboot ? "--reboot-argument=bootloader" : nullptr;
        // systemctl writes /run/systemd/reboot-param itself for RESTART2.
        // Keep ordinary reboots on the unprivileged logind path.
        auto task = arg
            ? g_subprocess_new(G_SUBPROCESS_FLAGS_NONE, nullptr, "/usr/bin/pkexec",
                               "/usr/bin/systemctl", "reboot", arg, nullptr)
            : g_subprocess_new(G_SUBPROCESS_FLAGS_NONE, nullptr, "/usr/bin/systemctl",
                               "reboot", nullptr);
        if (!task) return restart_error();
        busy = true;
        gtk_window_set_deletable(window, false);
        display_status();
        g_subprocess_wait_async(task, nullptr, restart_finished, nullptr);
    }), data);
    adw_dialog_present(ADW_DIALOG(d), GTK_WIDGET(window));
}
static GtkWidget *restart_button() {
    auto button = GTK_MENU_BUTTON(gtk_menu_button_new());
    gtk_menu_button_set_icon_name(button, "system-reboot-symbolic");
    gtk_widget_set_tooltip_text(GTK_WIDGET(button), _("reboot.action"));
    auto popover = gtk_popover_new();
    auto list = box(GTK_ORIENTATION_VERTICAL, 4);
    auto entry = [list](Destination destination, const char *label) {
        auto row = gtk_button_new_with_label(label);
        gtk_widget_add_css_class(row, "flat");
        g_signal_connect(row, "clicked", G_CALLBACK(confirm_restart),
                         GINT_TO_POINTER(static_cast<int>(destination)));
        add(list, row);
    };
    entry(Destination::System, _("reboot.system"));
    entry(Destination::Recovery, _("reboot.recovery"));
    entry(Destination::Fastboot, _("reboot.fastboot"));
    gtk_popover_set_child(GTK_POPOVER(popover), list);
    gtk_menu_button_set_popover(button, popover);
    return GTK_WIDGET(button);
}
static void show(GtkApplication *app, bool open_updates) {
    if (!window) {
        window = GTK_WINDOW(adw_application_window_new(app));
        gtk_window_set_title(window, _("app.name"));
        gtk_window_set_default_size(window, 540, 690);
        auto css = gtk_css_provider_new();
        gtk_css_provider_load_from_string(css,
            ".reading {padding: 15px;} .padded {padding: 22px;}"
            "progressbar.download trough, progressbar.download progress {"
            "  min-height: 3px; border-radius: 0; }");
        gtk_style_context_add_provider_for_display(gtk_widget_get_display(GTK_WIDGET(window)),
            GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
        g_object_unref(css);
        stack = ADW_VIEW_STACK(adw_view_stack_new());
        auto attach = [](GtkWidget *child, const char *name, const char *title, const char *image) {
            auto clamp = adw_clamp_new();
            gtk_widget_add_css_class(clamp, "padded");
            adw_clamp_set_child(ADW_CLAMP(clamp), child);
            auto scroll = gtk_scrolled_window_new();
            gtk_scrolled_window_set_policy(GTK_SCROLLED_WINDOW(scroll), GTK_POLICY_NEVER, GTK_POLICY_AUTOMATIC);
            gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(scroll), clamp);
            adw_view_stack_add_titled_with_icon(stack, scroll, name, title, image);
        };
        restart_menu = restart_button();
        attach(overview(), "overview", _("tab.overview"), "computer-symbolic");
        attach(updates(), "updates", _("tab.updates"), "folder-download-symbolic");
        kernel_page = box(GTK_ORIENTATION_VERTICAL, 12);
        attach(kernel_page, "kernels", _("tab.kernels"), "drive-harddisk-symbolic");
        checks = watch_checks<display_status>();
        auto header = adw_header_bar_new();
        adw_header_bar_pack_start(ADW_HEADER_BAR(header), restart_menu);
        auto tabs = adw_view_switcher_new();
        adw_view_switcher_set_stack(ADW_VIEW_SWITCHER(tabs), stack);
        adw_header_bar_set_title_widget(ADW_HEADER_BAR(header), tabs);
        auto view = adw_toolbar_view_new();
        adw_toolbar_view_add_top_bar(ADW_TOOLBAR_VIEW(view), header);
        adw_toolbar_view_set_content(ADW_TOOLBAR_VIEW(view), GTK_WIDGET(stack));
        adw_application_window_set_content(ADW_APPLICATION_WINDOW(window), view);
        g_signal_connect(window, "notify::is-active", G_CALLBACK(schedule), nullptr);
        g_signal_connect(stack, "notify::visible-child-name", G_CALLBACK(+[](GObject *, GParamSpec *, gpointer) {
            schedule(nullptr, nullptr, nullptr);
            auto page = adw_view_stack_get_visible_child_name(stack);
            if (g_str_equal(page, "updates")) show_updates();
            if (g_str_equal(page, "kernels")) list_kernels();
        }), nullptr);
        g_signal_connect(window, "close-request", G_CALLBACK(+[](GtkWindow *, gpointer) -> gboolean {
            if (busy) return TRUE;
            g_clear_object(&checks);
            window = nullptr;
            schedule(nullptr, nullptr, nullptr);
            return FALSE;
        }), nullptr);
    }
    if (open_updates) {
        adw_view_stack_set_visible_child_name(stack, "updates");
        show_updates();
    }
    gtk_window_present(window);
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
