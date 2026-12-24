// SPDX-License-Identifier: GPL-2.0-only
// Preloaded into the helper and dpkg. CUT=n kills them all at the n-th
// change of the disk, like a loss of power. CORRUPT=1 damages the first
// large write, which is the boot image.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

static void point(void) {
    const char *count = getenv("CUT_COUNT"), *cut = getenv("CUT");
    struct stat st;
    int fd = open(count, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (fd < 0) return;
    if (syscall(SYS_write, fd, ".", 1) == 1 && !fstat(fd, &st) && cut && st.st_size >= atoi(cut)) kill(0, SIGKILL);
    syscall(SYS_close, fd);
}

#define REAL(name) __typeof__(name) *real = dlsym(RTLD_NEXT, #name)
int fsync(int fd) { REAL(fsync); point(); return real(fd); }
void sync(void) { REAL(sync); point(); real(); }
int rename(const char *from, const char *to) { REAL(rename); point(); return real(from, to); }
int symlink(const char *to, const char *name) { REAL(symlink); point(); return real(to, name); }

ssize_t pwrite64(int fd, const void *data, size_t size, off64_t offset) {
    static int done;
    REAL(pwrite64);
    point();
    if (!getenv("CORRUPT") || done++ || size < 1 << 20) return real(fd, data, size, offset);
    char *copy = memcpy(malloc(size), data, size);
    copy[size / 2] ^= 1;
    ssize_t rc = real(fd, copy, size, offset);
    free(copy);
    return rc;
}
