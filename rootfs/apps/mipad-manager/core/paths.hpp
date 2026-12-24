// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <filesystem>

// Files shared by the interface and the privileged helper.
namespace paths {
inline const std::filesystem::path data = "/var/lib/mipad-manager";
inline const std::filesystem::path result = data / "result"; // Of the last installation.
inline const std::filesystem::path unfinished = "/run/smoke/unfinished-update"; // Its component.
inline const std::filesystem::path k0_config = "/etc/smokemainline/k0";
inline const std::filesystem::path k0_status = "/run/smoke/k0-status";
inline const std::filesystem::path k0_kernels = "/run/smoke/k0-kernels";
inline const std::filesystem::path k0_working = "/run/smoke/k0-working";
inline constexpr const char *helper = "/usr/libexec/mipad-update";
inline constexpr const char *reboot = "/usr/libexec/mipad-reboot";
} // namespace paths
