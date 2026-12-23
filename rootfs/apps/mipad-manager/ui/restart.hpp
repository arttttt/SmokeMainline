// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <gtk/gtk.h>

enum class Destination { System, Recovery, Fastboot };
void confirm_restart(Destination destination);
GtkWidget *restart_button();
