// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../core/files.hpp"
#include "../core/paths.hpp"
#include "../core/readiness.hpp"
#include <stdexcept>
#include <vector>

// Error handling and preconditions shared by all helper commands.
inline const fs::path pending = paths::data / "pending";
constexpr long max_asset = 128 * 1024 * 1024;

struct Failure : std::runtime_error {
    UpdateIssue issue;
    Failure(UpdateIssue issue, const string &detail) : std::runtime_error(detail), issue(issue) {}
};

void require(bool test, const string &message, UpdateIssue issue = UpdateIssue::integrity);
void check_ready();
void device_ready(UpdateIssue issue = readiness(read_battery()));
string command(std::vector<string> args);
void restart();
