// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "common.hpp"

// Receive a downloaded release as root. Some components install at once,
// others wait for the offline update before login.
void stage(const string &id);
void offline();
