// SPDX-License-Identifier: GPL-2.0-only
#include "transition.hpp"
#include "../core/status.hpp"
#include "../k0/device.hpp"
#include "../k0/payload.hpp"

bool app_update(const Release &r) {
    if (r.id != "kernel" || !fs::exists(k0::config)) return false;
    require(!kernel_restriction(r.id), "k0 trials unavailable", UpdateIssue::k0_readonly);
    return true;
}

string app_key() {
    return k0::read_file(k0::config / "k0-public.raw", 32);
}

void validate_transition(const Release &r, const string &payload) {
    require(r.peer == "*", "paired k0 release", UpdateIssue::incompatible);
    if (working_kernel(r.id))
        return k0::check_working_payload(payload, app_key(), r.tag, r.version, r.sequence, r.checksum);
    k0::check_payload(payload, app_key(), k0::running(), r.version, r.sequence, r.checksum);
}

size_t transition_size(const Release &r) {
    return working_kernel(r.id) ? k0::working_size : k0::transition_size;
}

string transition_name(const Release &r) {
    if (working_kernel(r.id)) return "k0-working.bin";
    return "k0-" + k0::hex(k0::View(k0::running().result).substr(16, 32)) + ".bin";
}

string read_transition(FILE *file, const Release &r) {
    string bytes(transition_size(r), 0);
    require(fread(bytes.data(), 1, bytes.size(), file) == bytes.size(), "incomplete k0 transition");
    return bytes;
}
