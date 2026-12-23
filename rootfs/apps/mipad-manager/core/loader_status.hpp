// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "files.hpp"
#include "paths.hpp"
#include <sstream>

// The result of the last k0 check, published by the privileged helper.
struct LoaderStatus {
    string state, version, image, key, result;
    string reason; // Why the installation needs to be restored.
    int error = 1;
    explicit LoaderStatus(const string &report = line(paths::k0_status)) {
        std::istringstream input(report);
        input >> state;
        if (state == "plain") input >> image;
        else if (state == "restore") input >> reason >> version;
        else if (state == "error") input >> error >> image;
        else input >> version >> image >> key >> result >> error;
    }
    static bool fingerprint(const string &value) {
        return value.size() == 64 && value.find_first_not_of("0123456789abcdef") == string::npos;
    }
    bool restorable() const { return state == "restore"; }
    bool installed() const {
        return (state == "development" || state == "working") && fingerprint(image) && fingerprint(key);
    }
    bool initial() const {
        return (state == "plain" || state == "error") && fingerprint(image);
    }

    bool eligible() const {
        return initial() || restorable() ||
               (installed() && state == "working" && !version.empty() && version != "-");
    }
    string binding(const string &kernel) const {
        if (!eligible()) return {};
        return state + reason + "/" + image + "/" + version + "/" + key + "/" + kernel;
    }
    string asset() const { return initial() ? image : "loader"; }
    bool matches(const string &release, const string &app_key, const string &kernel) const {
        if (!eligible() || !fingerprint(app_key)) return false;
        if (restorable()) return true; // A complete installation replaces all parts.
        if (initial()) return !kernel.empty() && release == kernel;
        return release == "-" && key == app_key;
    }
};

inline string loader_binding() {
    return LoaderStatus().binding(line("/proc/sys/kernel/osrelease"));
}
