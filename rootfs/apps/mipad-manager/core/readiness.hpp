// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "battery.hpp"
#include "files.hpp"

// Power and space, for an installation that is already under way.
inline UpdateIssue resources(const Battery &battery) {
    auto issue = battery.readiness();
    if (issue != UpdateIssue::none) return issue;
    std::error_code ec;
    auto space = fs::space("/", ec);
    if (ec || space.available < 512 * 1024 * 1024) return UpdateIssue::space;
    return UpdateIssue::none;
}

inline UpdateIssue readiness(const Battery &battery) {
    auto issue = resources(battery);
    if (issue != UpdateIssue::none) return issue;
    std::error_code ec;
    for (auto path : {"/system-update", "/etc/system-update"}) {
        auto type = fs::symlink_status(path, ec).type();
        if (type != fs::file_type::not_found) return UpdateIssue::pending;
    }
    return UpdateIssue::none;
}
