// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "common.hpp"

// HTTPS access for the unprivileged part of an update. Returns 200 or 404.
long request(const string &url, FILE *file, long limit, long seconds, long total = 0, long remaining = 0);
// The signed manifest of a release channel. Empty when nothing is published.
string channel_manifest(const string &id);
