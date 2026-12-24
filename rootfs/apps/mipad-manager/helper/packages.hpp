// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// Unpack, inspect and install the files of a verified release.
void unpack(const Release &release, const fs::path &dir);
std::vector<string> inspect(const Release &release, const fs::path &dir);
// Look for every problem that can be found without a change. Returns the
// packages for install().
std::vector<string> check_install(const Release &release, const fs::path &dir);
// Can be repeated after an interruption at any point.
void install(const Release &release, const fs::path &dir, const std::vector<string> &debs);
