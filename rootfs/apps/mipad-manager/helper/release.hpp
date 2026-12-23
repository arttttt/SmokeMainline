// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../core/system.hpp"
#include "common.hpp"
#include <json-glib/json-glib.h>

// A signed release manifest. Nothing here writes to the system.
struct Release {
    string id, version, checksum, peer, tag;
    long sequence = 0, size = 0;
    string english, russian, date;
    SystemPlan plan;
    std::vector<Asset> files;
    string url(const string &filename) const { return downloads(component(id)) + tag + "/" + filename; }
    long total() const {
        long result = 0;
        for (auto &file : files) result += file.size;
        return result;
    }
};

string field(JsonObject *obj, const char *key);
JsonObject *parse(JsonParser *parser, const string &text);
Release verify(const string &envelope, const string &id);
void verify_asset(const Release &release, const fs::path &dir);
void validate_file(FILE *file, const Asset &asset);
