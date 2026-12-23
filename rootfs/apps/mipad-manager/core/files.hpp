// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <glib.h>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>

namespace fs = std::filesystem;

using std::string;

struct CloseFile {
    void operator()(FILE *file) const { fclose(file); }
};

using FileStream = std::unique_ptr<FILE, CloseFile>;

inline string line(const fs::path &path) {
    std::ifstream in(path);
    string text;
    std::getline(in, text);
    return text.c_str(); // Device tree strings have a trailing NUL.
}

inline fs::path cache() {
    auto dir = fs::path(g_get_user_cache_dir()) / "mipad-manager";
    g_mkdir_with_parents(dir.c_str(), 0700);
    return dir;
}

inline bool save(const fs::path &file, const string &data) {
    return g_file_set_contents(file.c_str(), data.data(), data.size(), nullptr);
}
