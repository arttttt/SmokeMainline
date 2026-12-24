// SPDX-License-Identifier: GPL-2.0-only
#include "packages.hpp"
#include "../core/status.hpp"
#include "../k0/kernels.hpp"
#include "../k0/payload.hpp"
#include "transition.hpp"
#include <archive.h>
#include <archive_entry.h>
#include <fcntl.h>
#include <set>

static const char *packages[] = {"libegl-mesa0", "libgbm1", "libgl1-mesa-dri",
                                 "libglx-mesa0", "mesa-libgallium"};

void unpack(const Release &r, const fs::path &dir) {
    std::set<string> names;
    if (r.id == "kernel") names = {"boot.img", "smokemainline-kernel.deb"};
    else for (auto name : packages) names.insert(string(name) + ".deb");
    auto zip = archive_read_new();
    archive_read_support_format_zip(zip);
    require(archive_read_open_filename(zip, (dir / component(r.id).asset).c_str(), 65536) == ARCHIVE_OK, "ZIP");
    archive_entry *entry;
    int rc;
    while ((rc = archive_read_next_header(zip, &entry)) == ARCHIVE_OK) {
        const char *name = archive_entry_pathname(entry);
        require(name && names.erase(name) == 1 && archive_entry_filetype(entry) == AE_IFREG &&
                archive_entry_size(entry) > 0 && archive_entry_size(entry) <= max_asset, "ZIP contents");
        int fd = open((dir / name).c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
        require(fd >= 0 && archive_read_data_into_fd(zip, fd) == ARCHIVE_OK && !close(fd), "unpack");
    }
    archive_read_free(zip);
    require(rc == ARCHIVE_EOF && names.empty(), "incomplete ZIP");
}

std::vector<string> inspect(const Release &r, const fs::path &dir) {
    std::vector<string> debs;
    auto add = [&](const string &name, const string &version) {
        auto file = (dir / (name + ".deb")).string();
        auto field = [&](string key) {
            return command({"/usr/bin/dpkg-deb", "-f", file, key});
        };
        require(field("Package") == name && field("Version") == version &&
                field("Architecture") == "armhf", "package metadata");
        if (r.id == "mesa") require(field("Source") == "smokemesa", "unexpected Mesa");
        if (r.id == "system") require(field("Source") == system_package, "unexpected system package");
        debs.push_back(file);
    };
    if (r.id == "mesa") {
        for (auto name : packages) add(name, r.version);
    } else {
        for (auto &file : r.plan.downloads) add(fs::path(file.filename).stem().string(), file.version);
        add(component(r.id).package, r.version);
    }
    if (r.id == "kernel") {
        std::ifstream boot(dir / "boot.img", std::ios::binary);
        char magic[8];
        require(boot.read(magic, 8) && string(magic, 8) == "ANDROID!" &&
                fs::file_size(dir / "boot.img") > 2048, "boot.img");
    }
    return debs;
}

static fs::path boot_partition(const fs::path &image) {
    require(!k0::diagnostic_boot() && !fs::exists("/proc/device-tree/chosen/k0,boot-result") &&
            !fs::exists("/proc/device-tree/chosen/k0,signed-plan") &&
            !fs::exists(k0::config) && !fs::exists(k0::backup), "kernel layout", UpdateIssue::boot_layout);
    fs::path found;
    for (const auto &dev : fs::directory_iterator("/sys/class/block")) {
        auto name = dev.path().filename().string();
        if (name.rfind("mmcblk", 0) != 0 || !fs::exists(dev.path() / "partition") ||
            line(dev.path() / "../device/type") != "MMC") continue;
        std::ifstream props(dev.path() / "uevent");
        string key;
        while (std::getline(props, key)) {
            if (key != "PARTNAME=LNX") continue;
            require(found.empty(), "ambiguous boot partition");
            found = fs::path("/dev") / name;
            require(fs::is_block_file(found) && line(dev.path() / "ro") == "0" &&
                    std::stoull(line(dev.path() / "size")) * 512 >= fs::file_size(image),
                    "boot partition", UpdateIssue::boot_layout);
        }
    }
    require(!found.empty(), "no LNX");
    std::ifstream current(found, std::ios::binary);
    std::ifstream incoming(image, std::ios::binary);
    require(standalone_boot(current) && standalone_boot(incoming),
            "expected standalone kernels", UpdateIssue::boot_layout);
    return found;
}

static void install_app_kernel(const Release &r, const fs::path &dir) {
    auto payload = k0::read_file(dir / "transition.bin", transition_size(r));
    validate_transition(r, payload);
    auto key = app_key();
    auto incoming = k0::prepare(dir / "incoming", payload, key, [](auto deb, auto dest) {
        command({"/usr/bin/dpkg-deb", "--extract", deb, dest});
    });
    if (working_kernel(r.id)) {
        require(dir != pending, "unexpected offline working update", UpdateIssue::changed);
        device_ready();
        k0::update_working(incoming);
        return;
    }
    k0::Device store;
    k0::install_trial(store, incoming, key, k0::running());
    store.finish();
}

// Debian's container images turn off fsync in the dpkg configuration.
static void dpkg(const char *op, const std::vector<string> &items, bool simulate = false) {
    if (items.empty()) return;
    std::vector<string> args{"/usr/bin/dpkg", "--refuse-unsafe-io"};
    if (simulate) args.push_back("--no-act");
    args.push_back(op);
    args.insert(args.end(), items.begin(), items.end());
    command(args);
}

std::vector<string> check_install(const Release &r, const fs::path &dir) {
    auto debs = inspect(r, dir);
    if (app_update(r)) return debs;
    if (r.id == "kernel") boot_partition(dir / "boot.img");
    dpkg("--install", debs, true);
    dpkg("--remove", r.plan.remove, true);
    return debs;
}

static void install_packages(const Release &r, std::vector<string> debs) {
    if (r.id != "system") return dpkg("--install", debs);
    // Commit the new inventory last. A retry can skip completed packages.
    auto inventory = debs.back();
    debs.pop_back();
    dpkg("--install", debs);
    dpkg("--remove", r.plan.remove);
    dpkg("--install", {inventory});
}

// Only Manager may replace these packages.
static void hold_packages(const Release &r) {
    std::vector<string> holds{"/usr/bin/apt-mark", "hold"};
    if (r.id == "mesa") holds.insert(holds.end(), std::begin(packages), std::end(packages));
    else holds.push_back(component(r.id).package);
    if (r.id == "system") {
        for (const auto &[name, version] : read_inventory()) {
            const auto &states = package_states();
            auto it = states.find(name);
            require(it != states.end() && it->second.state == "installed" &&
                    it->second.version == version && it->second.source == system_package,
                    "system package verification", UpdateIssue::package);
            holds.push_back(name);
        }
    }
    command(holds);
}

// Put the old image back if the new one cannot be read back.
static void write_boot(const fs::path &image) {
    auto next = k0::read_file(image, 20 << 20);
    k0::File lnx(boot_partition(image), O_RDWR | O_EXCL);
    auto old = lnx.read(0, next.size());
    auto write = [&](const string &bytes) {
        return pwrite(lnx.fd, bytes.data(), bytes.size(), 0) == ssize_t(bytes.size()) && !fsync(lnx.fd) &&
               !ioctl(lnx.fd, BLKFLSBUF) && lnx.read(0, bytes.size()) == bytes;
    };
    if (next == old || write(next)) return;
    throw std::runtime_error(write(old) ? "LNX write, old kernel restored" : "LNX write");
}

// The kernel in LNX has its modules after every step. The old modules stay
// until the next update, for starting the old boot image from a computer.
static void install_kernel(const Release &r, const fs::path &dir, const std::vector<string> &debs) {
    const fs::path modules = "/usr/lib/modules", kept = paths::data / "old-modules";
    const auto replaced = dir / "replaced", hidden = dir / "modules";
    auto running = installed("kernel");
    command({"/usr/bin/dpkg-deb", "--extract", debs.back(), dir / "package"});
    if (running != r.version) {
        fs::remove_all(modules / r.version);
        k0::copy_tree(dir / "package/usr/lib/modules" / r.version, modules / r.version);
        k0::publish(replaced, running + "\n");
    }
    write_boot(dir / "boot.img");
    // From here a repeated installation already runs the new kernel. Hide
    // the old modules from dpkg, which would delete them.
    auto old = line(replaced), older = line(kept);
    if (!old.empty() && fs::exists(modules / old)) fs::rename(modules / old, hidden);
    install_packages(r, debs);
    if (!fs::exists(hidden)) return;
    if (!older.empty() && older != old && older != r.version) fs::remove_all(modules / older);
    fs::rename(hidden, modules / old);
    k0::publish(kept, old + "\n");
}

void install(const Release &r, const fs::path &dir, const std::vector<string> &debs) {
    if (app_update(r)) return install_app_kernel(r, dir);
    if (r.id == "kernel") install_kernel(r, dir, debs);
    else install_packages(r, debs);
    if (r.id != "manager") hold_packages(r);
    require(packaged(r.id) == r.version, "version check");
    require(save(paths::data / (r.id + ".sequence"), std::to_string(r.sequence)), "installed release");
}
