// SPDX-License-Identifier: GPL-2.0-only
#include "download.hpp"
#include "../core/components.hpp"
#include <curl/curl.h>
#include <glib.h>

struct Sink {
    FILE *file;
    long left, total, remaining;
    unsigned last = 0;
};

static size_t receive(char *block, size_t count, size_t width, void *ctx) {
    auto sink = static_cast<Sink *>(ctx);
    auto bytes = count * width;
    if (bytes > size_t(sink->left)) return 0;
    auto written = fwrite(block, 1, bytes, sink->file);
    sink->left -= written;
    // The signed asset size is available even for chunked HTTP responses.
    // Only fetch reports progress. Metadata checks have a limit, not a size.
    if (sink->total) {
        unsigned percent = 100LL * (sink->total - sink->remaining - sink->left) / sink->total;
        if (percent > sink->last) {
            sink->last = percent;
            printf("%u\n", percent);
            fflush(stdout);
        }
    }
    return written;
}

long request(const string &url, FILE *file, long limit, long seconds, long total, long remaining) {
    auto curl = curl_easy_init();
    require(curl, "curl init");
    Sink sink{file, limit, total, remaining};
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "MiPadManager/" MANAGER_VERSION);
    curl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, "https");
    curl_easy_setopt(curl, CURLOPT_REDIR_PROTOCOLS_STR, "https");
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(curl, CURLOPT_MAXREDIRS, 5L);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 6L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, seconds);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, receive);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &sink);
    curl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L);
    auto rc = curl_easy_perform(curl);
    long code = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
    curl_easy_cleanup(curl);
    require(code == 404 || (rc == CURLE_OK && code == 200), "download failed", UpdateIssue::download);
    return code;
}

string channel_manifest(const string &id) {
    FileStream file(tmpfile());
    require(bool(file), "cache");
    if (request(downloads(component(id)) + id + "-channel/latest.json", file.get(), 8191, 15) == 404) return {};
    rewind(file.get());
    char buf[8192];
    string text(buf, fread(buf, 1, sizeof(buf), file.get()));
    if (!text.empty() && text.back() == '\n') text.pop_back();
    require(!text.empty(), "empty manifest", UpdateIssue::download);
    return text;
}
