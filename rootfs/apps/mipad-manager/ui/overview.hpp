// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <gtk/gtk.h>

// Hardware readings and installed versions.
GtkWidget *overview_page();
void update_versions();
void poll_overview(bool visible);
