// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// Compare releases with the installed versions and download offered files.
bool newer(const Release &release);
int check(const string &id);
void fetch(const string &id, long expected);
