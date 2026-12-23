// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"

// The signed k0 records that let a kernel release start from APP.
bool app_update(const Release &release);
string app_key();
void validate_transition(const Release &release, const string &payload);
size_t transition_size(const Release &release);
string transition_name(const Release &release);
string read_transition(FILE *file, const Release &release);
