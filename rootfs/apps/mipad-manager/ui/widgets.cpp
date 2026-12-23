// SPDX-License-Identifier: GPL-2.0-only
#include "widgets.hpp"

GtkWidget *caption(const string &value, const char *style) {
    auto item = gtk_label_new(value.c_str());
    gtk_widget_add_css_class(item, style);
    gtk_label_set_xalign(GTK_LABEL(item), 0);
    gtk_label_set_wrap(GTK_LABEL(item), true);
    return item;
}

void set(GtkWidget *label, const string &value) {
    gtk_label_set_text(GTK_LABEL(label), value.c_str());
}

GtkWidget *icon(const char *name, int size) {
    auto image = gtk_image_new_from_icon_name(name);
    gtk_widget_add_css_class(image, "accent");
    gtk_image_set_pixel_size(GTK_IMAGE(image), size);
    return image;
}

GtkWidget *box(GtkOrientation orientation, int gap) {
    return gtk_box_new(orientation, gap);
}

void add(GtkWidget *parent, GtkWidget *child) {
    gtk_box_append(GTK_BOX(parent), child);
}

GtkWidget *card(GtkOrientation orientation, int gap) {
    auto item = box(orientation, gap);
    gtk_widget_add_css_class(item, "card");
    gtk_widget_add_css_class(item, "reading");
    return item;
}

void clear(GtkWidget *box) {
    while (auto child = gtk_widget_get_first_child(box)) gtk_box_remove(GTK_BOX(box), child);
}

void on_click(GtkWidget *button, std::function<void()> action) {
    g_signal_connect_data(button, "clicked", G_CALLBACK(+[](GtkButton *, gpointer data) {
        // The action may destroy the button and with it this function.
        auto run = *static_cast<std::function<void()> *>(data);
        run();
    }), new std::function<void()>(std::move(action)), +[](gpointer data, GClosure *) {
        delete static_cast<std::function<void()> *>(data);
    }, G_CONNECT_DEFAULT);
}

GtkWidget *button(const char *title, std::function<void()> action) {
    auto item = gtk_button_new_with_label(title);
    on_click(item, std::move(action));
    return item;
}
