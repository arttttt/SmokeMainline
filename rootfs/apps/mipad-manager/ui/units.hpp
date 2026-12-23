// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <cstdio>
#include <string>

// Insert a number into a translated format with one %s.
inline std::string units(const char *format, double value, int precision = 0) {
    char text[64];
    snprintf(text, sizeof(text), "%.*f", precision, value);
    std::string result = format;
    auto place = result.find("%s");
    if (place != std::string::npos) result.replace(place, 2, text);
    return result;
}
