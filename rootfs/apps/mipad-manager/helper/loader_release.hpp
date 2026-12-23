// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// Finding and downloading the k0 files that suit this tablet.
// All installed public versions use the same signed template. An installer
// belongs to one standalone kernel: the one in LNX for a first installation,
// or the published one when both partitions are rebuilt.
struct LoaderChoice {
    bool found = false;
    string kernel; // Manifest of the kernel release needed for a restore.
};
LoaderChoice select_loader(Release &release);
void fetch_loader(Release release);
