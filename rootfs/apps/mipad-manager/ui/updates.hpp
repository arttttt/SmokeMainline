// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <gtk/gtk.h>

// One card for every component with its state and available release.
GtkWidget *updates_page();
void show_updates();
void refresh_updates();
