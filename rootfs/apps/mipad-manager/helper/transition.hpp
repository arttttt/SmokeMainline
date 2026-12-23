// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "release.hpp"
#include "../k0/format.hpp"

// The signed k0 records that let a kernel release start from APP.
constexpr const char *records_name = "k0-working.bin";
void check_records(const Release &release, k0::View records, k0::View key);
bool app_update(const Release &release);
string app_key();
void validate_transition(const Release &release, const string &payload);
size_t transition_size(const Release &release);
string transition_name(const Release &release);
string read_transition(FILE *file, const Release &release);
