// SPDX-License-Identifier: GPL-2.0-only
#pragma once

// Helper exit codes are also returned by pkexec. Leave 126 and 127 to polkit.
enum class UpdateIssue {
    none = 0, low = 20, no_charge, unknown_charge, space, pending, device,
    download, integrity, changed, package, incompatible, busy, reboot, boot_layout,
    k0_app, k0_modules, k0_backup, k0_readonly = 38, k0_kernel, k0_layout, k0_erase,
    k0_incompatible = 44, k0_write, unfinished, cancelled = 126, denied = 127
};
