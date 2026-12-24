// SPDX-License-Identifier: GPL-2.0-only
// Only the desktop user contacts GitHub. The privileged helper receives
// a signed manifest followed by the asset on stdin, never a user path.
#include "../core/status.hpp"
#include "../k0/health.hpp"
#include "../k0/kernels.hpp"
#include "../k0/model.hpp"
#include "catalog.hpp"
#include "loader.hpp"
#include "offline.hpp"
#include "packages.hpp"
#include "stage.hpp"
#include "transition.hpp"
#include <fcntl.h>
#include <iostream>
#include <sys/file.h>
#include <sys/stat.h>

using Arguments = std::vector<string>;

enum class Caller {
    user,      // An ordinary process. Refuses root.
    root,      // pkexec or a system service.
    developer, // A root shell, for a provisioned development tablet.
    worker,    // The transient service started by stage-k0.
};
enum class Lock {
    none,
    busy, // Fail while another update is running.
    wait, // postinst queues a scan while the previous updater owns the lock.
};
struct Command {
    const char *name;
    size_t least, most; // Number of arguments.
    Caller caller;
    Lock lock;
    bool after_loader; // Refuse while a new k0 waits for its first boot.
    int (*run)(const Arguments &, int lock);
};

static int check_all(const Arguments &, int) {
    int fd = open((cache() / "lock").c_str(), O_RDWR | O_CREAT, 0600);
    require(fd >= 0 && !flock(fd, LOCK_EX), "check lock");
    int result = 0;
    for (auto &item : components) {
        int code = check(item.id);
        if (!result) result = code;
    }
    save(cache() / "checked", std::to_string(g_get_real_time()));
    return result;
}

static const string &package_component(const string &id) {
    require(find_component(id), "component");
    require(id != "k0", "use the dedicated loader installer");
    return id;
}

static int verify_directory(const Arguments &args, int) {
    auto r = verify(line(fs::path(args[1]) / "latest.json"), package_component(args[0]));
    verify_asset(r, args[1]);
    if (r.id == "mesa" || r.id == "kernel") unpack(r, args[1]);
    inspect(r, args[1]);
    return 0;
}

// Offline inspection of ordinary files only. No caller-supplied key or path
// is accepted by the privileged update process.
static int inspect_initial_kit(const Arguments &args, int) {
    auto read = [](const fs::path &path, size_t size) {
        require(fs::is_regular_file(path) && fs::file_size(path) == size, "k0 record size");
        string bytes(size, 0);
        std::ifstream input(path, std::ios::binary);
        require(bool(input.read(bytes.data(), size)), "k0 record");
        return bytes;
    };
    require(fs::is_regular_file(args[0]), "expected an LNX image copy");
    std::ifstream image(args[0], std::ios::binary);
    k0::InitialKit kit;
    require(k0::initial_kit(image, args[1], args[2], read(args[3], 32), read(args[4], 576),
                            read(args[5], 512), kit), "initial k0 working kit", UpdateIssue::boot_layout);
    std::cout << kit.directory << '\n';
    return 0;
}

// Model an installation in a directory. See scripts/k0.py.
static int install_copy(const Arguments &args, int) {
    k0::Copy store(args[0]);
    const auto &profile = args[5];
    require(profile == "public" || profile == "dev", "k0 profile");
    k0::Running boot{k0::read_file(args[2], k0::report_size), args[3], profile == "dev"};
    auto incoming = k0::staged(args[1]);
    auto key = k0::read_file(args[4], 32);
    if (k0::validate_plan(incoming.plan(), key)) {
        k0::install_trial(store, incoming, key, boot);
        return 0;
    }
    auto state = store.read_pair();
    k0::check(k0::zero(state.a) && k0::zero(state.b), "unexpected attempts");
    auto emergency = k0::read_file(fs::path(args[0]) / "embedded.sha256", 32);
    k0::check(emergency.size() == 32, "missing embedded image digest");
    k0::install_working(store, incoming, key, boot, emergency);
    return 0;
}

// Staging is private to this process and disappears after delivery.
static int install_development(const Arguments &args, int) {
    struct stat st{};
    require(!lstat(".", &st) && !st.st_uid && !(st.st_mode & 0077), "expected a private development directory");
    auto incoming = k0::staged(fs::current_path());
    k0::change_working([&](k0::Device &store, const k0::Installed &installed, const k0::Running &boot) {
        require(boot.dev && installed.state == "development" &&
                k0::hex(k0::digest(installed.plan)) == args[0], "development plan changed");
        k0::install_working(store, incoming, installed.key, boot, installed.emergency, true);
    });
    return 0;
}

static int confirm_trial(const Arguments &, int) {
    require(fs::is_regular_file("/run/smoke/k0-trial"), "no pending k0 trial");
    auto seq = k0::accept(app_key());
    save(paths::data / "kernel.sequence", std::to_string(seq));
    save(paths::result, "kernel OK");
    restart();
    return 0;
}

static constexpr Command commands[] = {
    {"check", 0, 0, Caller::user, Lock::none, false, check_all},
    {"fetch", 2, 2, Caller::user, Lock::none, false,
     [](const Arguments &a, int) { return require(find_component(a[0]), "component"), fetch(a[0], std::stol(a[1])), 0; }},
    {"verify", 2, 2, Caller::user, Lock::none, false, verify_directory},
    {"verify-k0-initial", 6, 6, Caller::user, Lock::none, false, inspect_initial_kit},
    {"install-k0-copy", 6, 6, Caller::user, Lock::none, false, install_copy},
    {"stage", 1, 1, Caller::root, Lock::busy, true,
     [](const Arguments &a, int) { return stage(package_component(a[0])), 0; }},
    // These two repair the state left by an interrupted loader boot.
    {"stage-k0", 0, 1, Caller::root, Lock::busy, false,
     [](const Arguments &a, int lock) { return stage_loader(a.empty() ? "" : a[0], lock), 0; }},
    {"apply-k0", 1, 1, Caller::worker, Lock::busy, false,
     [](const Arguments &a, int) { return live_loader(a[0]), 0; }},
    {"protect-k0", 0, 0, Caller::worker, Lock::wait, false,
     [](const Arguments &, int) { return protect_loader(), 0; }},
    {"k0-status", 0, 0, Caller::root, Lock::wait, false,
     [](const Arguments &, int) { return publish_unfinished(), k0::report_status(), 0; }},
    {"select-kernel", 2, 2, Caller::root, Lock::busy, true,
     [](const Arguments &a, int) { return k0::kernel_action(a[0], a[1], false), 0; }},
    {"remove-kernel", 2, 2, Caller::root, Lock::busy, true,
     [](const Arguments &a, int) { return k0::kernel_action(a[0], a[1], true), 0; }},
    {"confirm-k0", 0, 0, Caller::root, Lock::busy, true, confirm_trial},
    {"install-dev", 1, 1, Caller::developer, Lock::busy, true, install_development},
    {"resume", 0, 0, Caller::root, Lock::busy, true,
     [](const Arguments &, int) { return resume(), 0; }},
    {"offline", 0, 0, Caller::root, Lock::busy, true,
     [](const Arguments &, int) { return offline(), 0; }},
};

static void authorize(Caller caller) {
    bool root = geteuid() == 0, shell = root && !getuid() && !getenv("PKEXEC_UID");
    bool allowed = caller == Caller::user ? !root :
                   caller == Caller::root ? root :
                   caller == Caller::developer ? shell : shell && getenv("INVOCATION_ID");
    require(allowed, "authorization required");
}

static int take_lock(Lock lock) {
    if (lock == Lock::none) return -1;
    fs::create_directories(paths::data);
    int fd = open((paths::data / "lock").c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    // Mutating commands must never queue behind another installation.
    require(fd >= 0 && !flock(fd, lock == Lock::wait ? LOCK_EX : LOCK_EX | LOCK_NB),
            "update in progress", UpdateIssue::busy);
    return fd;
}

int main(int argc, char **argv) try {
    umask(0077);
    const string name = argc > 1 ? argv[1] : "";
    const Arguments args(argv + std::min(argc, 2), argv + argc);
    for (auto &command : commands) {
        if (name != command.name) continue;
        if (args.size() < command.least || args.size() > command.most) return 2;
        authorize(command.caller);
        int lock = take_lock(command.lock);
        if (command.after_loader)
            require(!fs::exists(fs::symlink_status(k0::awaiting)), "loader boot pending", UpdateIssue::pending);
        return command.run(args, lock);
    }
    return 2;
} catch (const Failure &e) {
    std::cerr << e.what() << " (" << static_cast<int>(e.issue) << ")\n";
    return static_cast<int>(e.issue);
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
