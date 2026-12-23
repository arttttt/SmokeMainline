// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <functional>
#include <string>

// Installing, restoring and updating k0. The page supplies its own way to
// show a note and an operation without a known duration.
struct LoaderView {
    std::function<void(const std::string &)> note;
    std::function<void(bool)> working;
};
void connect_loader(LoaderView view);
std::string loader_description();
// Confirm a downloaded or local package. An empty version accepts any.
void offer_loader(const std::string &bytes, const std::string &version);
void choose_loader();
