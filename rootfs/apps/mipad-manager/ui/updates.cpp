// SPDX-License-Identifier: GPL-2.0-only
#include "updates.hpp"
#include "../core/readiness.hpp"
#include "../core/status.hpp"
#include "app.hpp"
#include "loader.hpp"
#include "overview.hpp"
#include <unistd.h>
#include <memory>

struct Card {
    const Component *component = nullptr;
    GtkWidget *button = nullptr, *installed = nullptr, *state = nullptr;
    GtkWidget *details = nullptr, *notes = nullptr, *progress = nullptr;
    long confirmed = 0; // Sequence of the release that the user agreed to.

    string id() const { return component->id; }
    Status status() const { return ::status(component->id); }
};
static std::array<Card, components.size()> cards;
static GtkWidget *headline, *note, *check_button, *file_button;

static void show_note(const string &text) {
    set(note, text);
    gtk_widget_set_visible(note, !text.empty());
}
static void fail(UpdateIssue issue) {
    show_note(app::explain(issue));
    app::show_issue(issue);
}

static const char *describe(const Status &status) {
    if (status.available()) return _("status.available");
    if (status.state == "no-loader") return _("loader.no_package");
    if (status.state == "current") return _("status.current");
    if (status.state == "development") return _("status.development");
    if (status.state == "restricted")
        return LoaderStatus().restorable() ? _("status.restore_first") : _("status.restricted");
    if (status.state == "no-working-kit") return _("status.no_working_kit");
    return status.state == "error" ? _("status.failed") : _("status.unknown");
}

// The component whose installation was interrupted. It comes first, only
// Manager and k0 can be installed meanwhile.
static string unfinished() { return line(paths::unfinished); }

static void refresh(Card &card, const Status &status) {
    const auto id = card.id(), waiting = unfinished();
    const bool available = status.available(), first = status.local == absent;
    auto version = status.local.empty() ? string(_("common.unavailable")) : status.display(id, status.local);
    auto installed = first ? string(_("status.not_installed")) : string(_("status.installed")) + "  " + version;
    auto action = first ? _("action.install") : _("action.update");
    bool actionable = available, stateful = true;
    if (id == "k0") {
        LoaderStatus loader;
        installed = loader_description();
        stateful = loader.eligible();
        if (loader.restorable()) {
            // A broken loader always has a remedy, even before the first check.
            action = _("action.restore");
            actionable = true;
        }
        gtk_widget_set_visible(file_button, loader.initial() || loader.installed());
        gtk_widget_set_sensitive(file_button, !app::busy());
    }
    if (id == waiting) {
        action = _("action.finish");
        actionable = true;
    } else if (!waiting.empty() && id != "manager" && id != "k0") actionable = false;
    set(card.installed, installed);
    string state = id == waiting ? _("status.unfinished") : describe(status);
    if (available && id != waiting) state += "  " + status.target(id);
    set(card.state, state);
    gtk_widget_set_visible(card.state, stateful);
    if (available) gtk_widget_add_css_class(card.state, "accent");
    else gtk_widget_remove_css_class(card.state, "accent");

    if (status.changes.empty()) gtk_expander_set_expanded(GTK_EXPANDER(card.details), false);
    gtk_widget_set_visible(card.details, !status.changes.empty());
    auto title = string(_("updates.changes"));
    if (!status.version.empty()) title += " · " + status.display(id, status.version);
    gtk_expander_set_label(GTK_EXPANDER(card.details), title.c_str());
    auto notes = status.actions.empty() ? status.changes : status.actions + "\n\n" + status.changes;
    set(card.notes, notes);

    gtk_button_set_label(GTK_BUTTON(card.button), action);
    gtk_widget_set_visible(card.button, actionable);
    gtk_widget_set_sensitive(card.button, !app::busy());
}

void refresh_updates() {
    if (!headline) return;
    bool available = false, unknown = false, failed = false;
    for (auto &card : cards) {
        auto status = card.status();
        available |= status.available();
        failed |= status.state == "error";
        unknown |= status.state == "unknown";
        refresh(card, status);
    }
    set(headline, !unfinished().empty() ? _("status.unfinished") : available ? _("updates.available") : failed ? _("updates.failed")
        : unknown ? _("tab.updates") : _("status.current"));
    gtk_widget_set_sensitive(check_button, !app::busy());
    update_versions();
}

static void check() {
    if (app::busy()) return;
    bool started = app::run({paths::helper, "check"}, [](int status) {
        gtk_button_set_label(GTK_BUTTON(check_button), _("action.check"));
        auto issue = static_cast<UpdateIssue>(status);
        if (!status) show_note({});
        else if (status < 0 || status == 1 || issue == UpdateIssue::download) show_note(_("updates.network_error"));
        else show_note(app::explain(issue));
    });
    if (!started) return show_note(_("updates.launch_error"));
    show_note({});
    gtk_button_set_label(GTK_BUTTON(check_button), _("updates.checking"));
}

// A running "fetch". The helper prints its progress in percent. It ends by
// asking for authorization and installing, except for k0: these files come
// back through descriptor 3 for confirmation.
struct Download {
    Card &card;
    FileStream file;
};

static string contents(FILE *file) {
    if (fseek(file, 0, SEEK_END)) throw std::runtime_error("loader size");
    string bytes(ftell(file), 0);
    rewind(file);
    if (fread(bytes.data(), 1, bytes.size(), file) != bytes.size()) throw std::runtime_error("loader read");
    return bytes;
}

static void downloaded(Download &download, int status) {
    auto &card = download.card;
    auto issue = static_cast<UpdateIssue>(status < 0 ? 1 : status);
    gtk_widget_set_visible(card.progress, false);
    if (!status && card.id() == "manager") {
        g_spawn_command_line_async("systemctl --user restart mipad-indicator.service", nullptr);
        execl("/usr/bin/mipad-manager", "mipad-manager", "--updates", nullptr);
    }
    app::set_busy(false);
    if (issue == UpdateIssue::cancelled) return show_note(_("updates.cancelled"));
    if (status) return fail(issue);
    if (!download.file) return show_note(_("updates.restarting"));
    auto release = card.status();
    if (!release.available() || release.sequence != card.confirmed) return show_note(_("updates.changed"));
    try { offer_loader(contents(download.file.get()), release.version); }
    catch (const std::exception &) { show_note(_("loader.invalid")); }
}

static void read_progress(GDataInputStream *stream, GtkWidget *bar) {
    g_data_input_stream_read_line_async(stream, G_PRIORITY_DEFAULT, nullptr,
                                        +[](GObject *source, GAsyncResult *result, gpointer data) {
        auto stream = G_DATA_INPUT_STREAM(source);
        g_autofree char *line = g_data_input_stream_read_line_finish(stream, result, nullptr, nullptr);
        if (!line || !app::window) return;
        auto bar = static_cast<GtkWidget *>(data);
        guint64 percent;
        if (g_ascii_string_to_unsigned(line, 10, 0, 100, &percent, nullptr))
            gtk_progress_bar_set_fraction(GTK_PROGRESS_BAR(bar), percent / 100.);
        read_progress(stream, bar);
    }, bar);
}

static void download(Card &card) {
    if (app::busy()) return;
    auto status = card.status();
    if (!status.available() || status.sequence != card.confirmed) {
        refresh_updates();
        return show_note(_("updates.changed"));
    }
    g_autoptr(GSubprocessLauncher) launcher = g_subprocess_launcher_new(G_SUBPROCESS_FLAGS_STDOUT_PIPE);
    FileStream file;
    if (card.id() == "k0") {
        file.reset(tmpfile());
        int fd = file ? dup(fileno(file.get())) : -1;
        if (fd < 0) return show_note(_("updates.launch_error"));
        g_subprocess_launcher_take_fd(launcher, fd, 3);
    }
    auto process = g_subprocess_launcher_spawn(launcher, nullptr, paths::helper, "fetch", card.component->id,
                                               std::to_string(status.sequence).c_str(), nullptr);
    if (!process) return show_note(_("updates.launch_error"));
    app::set_busy(true);
    show_note({});
    gtk_progress_bar_set_fraction(GTK_PROGRESS_BAR(card.progress), 0.);
    gtk_widget_set_visible(card.progress, true);
    g_autoptr(GDataInputStream) lines = g_data_input_stream_new(g_subprocess_get_stdout_pipe(process));
    read_progress(lines, card.progress);
    g_subprocess_wait_async(process, nullptr, +[](GObject *source, GAsyncResult *result, gpointer data) {
        std::unique_ptr<Download> download(static_cast<Download *>(data));
        g_autoptr(GSubprocess) process = G_SUBPROCESS(source);
        g_subprocess_wait_finish(process, result, nullptr);
        if (app::window) downloaded(*download, app::exit_status(process));
    }, new Download{card, std::move(file)});
}

static void finish(const Card &card) {
    app::ask(_(card.component->title), _("updates.confirm_finish"), _("action.finish"), ADW_RESPONSE_SUGGESTED, [] {
        bool started = app::run({"/usr/bin/pkexec", paths::helper, "resume"}, [](int status) {
            auto issue = static_cast<UpdateIssue>(status < 0 ? 1 : status);
            if (issue == UpdateIssue::cancelled) show_note(_("updates.cancelled"));
            else if (status) fail(issue);
            else show_note(_("updates.restarting"));
        });
        show_note(started ? "" : _("updates.launch_error"));
    });
}

static const char *consequences(const string &id) {
    if (id == "manager") return _("updates.confirm_manager");
    if (id != "kernel") return _("updates.confirm_system");
    return working_kernel(id) ? _("updates.confirm_kernel") : _("updates.confirm_standalone");
}

static void confirm(Card &card) {
    if (card.id() == unfinished()) return finish(card);
    auto status = card.status();
    if (!status.available()) return check();
    auto issue = readiness(read_battery());
    if (issue != UpdateIssue::none) return fail(issue);
    card.confirmed = status.sequence;
    // Confirm the verified k0 package after download, just like a local file.
    if (card.id() == "k0") return download(card);
    auto title = string(_(card.component->title)) + " · " + status.target(card.id());
    string text = consequences(card.id());
    if (!status.actions.empty()) text = status.actions + "\n\n" + text;
    app::ask(title.c_str(), text.c_str(), status.local == absent ? _("action.install") : _("action.update"),
             ADW_RESPONSE_SUGGESTED, [&card] { download(card); });
}

void show_updates() {
    refresh_updates();
    for (auto &card : cards)
        if (card.status().state == "unknown") return check();
}

static GtkWidget *build(Card &card) {
    auto frame = gtk_overlay_new();
    gtk_widget_add_css_class(frame, "card");
    gtk_widget_set_overflow(frame, GTK_OVERFLOW_HIDDEN);
    auto column = box(GTK_ORIENTATION_VERTICAL, 5);
    gtk_widget_add_css_class(column, "reading");
    gtk_overlay_set_child(GTK_OVERLAY(frame), column);

    auto top = box(GTK_ORIENTATION_HORIZONTAL, 9);
    add(top, icon(card.component->icon));
    auto name = caption(_(card.component->title), "heading");
    gtk_widget_set_hexpand(name, true);
    add(top, name);
    if (card.id() == "k0") add(top, file_button = button(_("loader.file"), choose_loader));
    card.button = button(_("action.update"), [&card] { confirm(card); });
    gtk_widget_set_valign(card.button, GTK_ALIGN_CENTER);
    gtk_widget_add_css_class(card.button, "suggested-action");
    add(top, card.button);
    add(column, top);

    card.installed = caption({}, "dim-label");
    card.state = caption({}, "body");
    card.notes = caption({}, "body");
    for (auto item : {card.installed, card.state, card.notes}) {
        gtk_label_set_wrap_mode(GTK_LABEL(item), PANGO_WRAP_WORD_CHAR);
        gtk_label_set_max_width_chars(GTK_LABEL(item), 52);
    }
    add(column, card.installed);
    add(column, card.state);
    card.details = gtk_expander_new(nullptr);
    gtk_widget_set_margin_top(card.details, 5);
    gtk_widget_set_margin_top(card.notes, 8);
    gtk_expander_set_child(GTK_EXPANDER(card.details), card.notes);
    add(column, card.details);

    card.progress = gtk_progress_bar_new();
    gtk_widget_set_valign(card.progress, GTK_ALIGN_END);
    gtk_widget_add_css_class(card.progress, "download");
    gtk_widget_set_visible(card.progress, false);
    gtk_overlay_add_overlay(GTK_OVERLAY(frame), card.progress);
    return frame;
}

// Move the bar while the helper checks partitions. It reports no progress.
static void pulse(GtkWidget *bar, bool active) {
    static guint timer = 0;
    gtk_widget_set_visible(bar, active);
    if (timer) g_source_remove(timer);
    timer = !active ? 0 : g_timeout_add(110, +[](gpointer data) -> gboolean {
        gtk_progress_bar_pulse(GTK_PROGRESS_BAR(data));
        return G_SOURCE_CONTINUE;
    }, bar);
}

GtkWidget *updates_page() {
    auto page = box(GTK_ORIENTATION_VERTICAL, 18);
    gtk_widget_set_valign(page, GTK_ALIGN_CENTER);
    add(page, icon("folder-download-symbolic", 42));
    headline = caption({}, "title-1");
    gtk_label_set_xalign(GTK_LABEL(headline), 0.5);
    add(page, headline);
    auto group = box(GTK_ORIENTATION_VERTICAL, 12);
    for (size_t i = 0; i < cards.size(); ++i) {
        cards[i].component = &components[i];
        add(group, build(cards[i]));
        if (cards[i].id() == "k0") connect_loader({show_note, [bar = cards[i].progress](bool on) { pulse(bar, on); }});
    }
    add(page, group);
    check_button = button(_("action.check"), check);
    gtk_widget_add_css_class(check_button, "flat");
    gtk_widget_add_css_class(check_button, "accent");
    gtk_widget_set_halign(check_button, GTK_ALIGN_CENTER);
    add(page, check_button);
    note = caption({}, "dim-label");
    gtk_widget_set_visible(note, false);
    gtk_label_set_xalign(GTK_LABEL(note), 0.5);
    add(page, note);
    app::on_change(refresh_updates);
    refresh_updates();
    return page;
}
