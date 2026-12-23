// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// Unpack, inspect and install the files of a verified release.
void unpack(const Release &release, const fs::path &dir);
std::vector<string> inspect(const Release &release, const fs::path &dir);
fs::path boot_partition(const fs::path &image);
void install(const Release &release, const fs::path &dir);
