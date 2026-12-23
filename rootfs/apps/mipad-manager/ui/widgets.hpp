// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../core/text.hpp"
#include <adwaita.h>
#include <functional>
#include <string>

// Small GTK helpers without any knowledge of the application.
using std::string;

GtkWidget *caption(const string &value, const char *style);
void set(GtkWidget *label, const string &value);
GtkWidget *icon(const char *name, int size = 21);
GtkWidget *box(GtkOrientation orientation, int gap);
void add(GtkWidget *parent, GtkWidget *child);
GtkWidget *card(GtkOrientation orientation, int gap);
void clear(GtkWidget *box);
GtkWidget *button(const char *title, std::function<void()> action);
void on_click(GtkWidget *button, std::function<void()> action);
