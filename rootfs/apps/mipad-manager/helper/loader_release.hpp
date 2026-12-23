// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// Finding and downloading the k0 files that suit this tablet. All public
// tablets use the same signed loader. An installation also needs the
// published kernel, because it rebuilds both LNX and APP.
struct LoaderChoice {
    bool found = false;
    string kernel; // Manifest of the kernel release for an installation.
};
LoaderChoice select_loader(Release &release);
void fetch_loader(Release release);
