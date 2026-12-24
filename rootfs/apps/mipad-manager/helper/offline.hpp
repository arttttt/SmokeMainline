// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "common.hpp"

// An installation that runs before login. Its verified files wait in
// `pending`. The /system-update link sends the next boot to offline().
void check_unfinished(const string &id);
void schedule(const fs::path &dir);
void offline();

// Power loss or an error can leave `pending` without the link. The user
// finishes such an installation from the window.
void resume();
void publish_unfinished();
void replace_pending_kernel();
