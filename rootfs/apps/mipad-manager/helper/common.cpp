// SPDX-License-Identifier: GPL-2.0-only
#include "common.hpp"
#include <glib.h>
#include <sys/wait.h>
#include <unistd.h>

void require(bool test, const string &message, UpdateIssue issue) {
    if (!test) throw Failure(issue, message);
}

void check_ready() {
    auto issue = readiness(read_battery());
    if (issue != UpdateIssue::none) throw Failure(issue, "update prerequisites");
}

void device_ready() {
    require(line("/etc/smokemainline-release") == "smokemainline-armhf-v1" &&
            line("/proc/device-tree/compatible") == "xiaomi,mocha", "wrong device", UpdateIssue::device);
    check_ready();
}

string command(std::vector<string> args) {
    std::vector<char *> argv;
    for (auto &arg : args) argv.push_back(arg.data());
    argv.push_back(nullptr);
    int rc = -1;
    g_autofree char *out = nullptr;
    auto started = g_spawn_sync(nullptr, argv.data(), nullptr, G_SPAWN_DEFAULT, nullptr,
                                nullptr, &out, nullptr, &rc, nullptr);
    require(started && rc == 0, args.front(), args.front() == "/usr/bin/systemctl" ?
            UpdateIssue::reboot : UpdateIssue::package);
    return out ? g_strchomp(out) : "";
}

void restart() {
    sync();
    command({"/usr/bin/systemctl", "--no-block", "reboot"});
}
