// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "common.hpp"

// Installing, restoring and updating k0 with root privileges.
void stage_loader(const string &consent, int lock);
void live_loader(const string &ticket);
void protect_loader();
// Steps of stage_loader and live_loader, also used by the installer test.
void unpack_loader(const string &bytes, const fs::path &dir);
void install_loader(const fs::path &dir, bool apply, const string &consent = {});
