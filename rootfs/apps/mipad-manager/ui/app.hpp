// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../core/battery.hpp"
#include "widgets.hpp"
#include <functional>
#include <vector>

// The window, its busy state and everything that needs both. Only one
// privileged operation runs at a time and it keeps the window open.
namespace app {
extern GtkWindow *window;

bool busy();
void set_busy(bool value);
void on_change(std::function<void()> listener); // The busy state changed.

string explain(UpdateIssue issue);
void show_issue(UpdateIssue issue);
void message(const char *title, const char *text = nullptr);
void ask(const char *title, const char *text, const char *accept, AdwResponseAppearance appearance,
         std::function<void()> action);

// Runs a program. The window stays busy until it finishes. The callback
// receives the exit status, or -1 if there is none.
bool run(const std::vector<string> &command, std::function<void(int)> done);
int exit_status(GSubprocess *process);
} // namespace app
