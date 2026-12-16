// SPDX-License-Identifier: GPL-2.0-only
// Enumerate on an SDP without providing a data function on the public image.
#include <endian.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <grp.h>
#include <linux/usb/functionfs.h>
#include <pwd.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>

static void put(int fd, const void *buf, size_t len, const char *name)
{
	ssize_t n = write(fd, buf, len);

	if (n < 0)
		err(1, "%s", name);
	if ((size_t)n != len)
		errx(1, "short write to %s", name);
}

static void attribute(const char *name, const char *value)
{
	int fd = open(name, O_WRONLY);

	if (fd < 0)
		err(1, "%s", name);
	put(fd, value, strlen(value), name);
	close(fd);
}

static void directory(const char *path)
{
	if (mkdir(path, 0700) && errno != EEXIST)
		err(1, "%s", path);
}

static void describe(int ep0)
{
	const struct usb_interface_descriptor interface = {
		.bLength = USB_DT_INTERFACE_SIZE,
		.bDescriptorType = USB_DT_INTERFACE,
		.bNumEndpoints = 0,
		.bInterfaceClass = USB_CLASS_VENDOR_SPEC,
	};
	const struct {
		struct usb_functionfs_descs_head_v2 header;
		__le32 fs_count, hs_count;
		struct usb_interface_descriptor fs, hs;
	} __attribute__((packed)) desc = {
		.header.magic = htole32(FUNCTIONFS_DESCRIPTORS_MAGIC_V2),
		.header.length = htole32(sizeof(desc)),
		.header.flags = htole32(FUNCTIONFS_HAS_FS_DESC | FUNCTIONFS_HAS_HS_DESC),
		.fs_count = htole32(1), .hs_count = htole32(1),
		.fs = interface, .hs = interface,
	};
	const struct usb_functionfs_strings_head strings = {
		.magic = htole32(FUNCTIONFS_STRINGS_MAGIC),
		.length = htole32(sizeof(strings)),
	};

	put(ep0, &desc, sizeof(desc), "descriptors");
	put(ep0, &strings, sizeof(strings), "strings");
}

int main(void)
{
	const char *runtime = getenv("RUNTIME_DIRECTORY");
	struct passwd *user = getpwnam("nobody");
	glob_t udcs = {0};
	int dir, ep0;

	if (!runtime || !user)
		errx(1, "missing runtime directory or unprivileged user");
	if (glob("/sys/class/udc/*", 0, NULL, &udcs) || udcs.gl_pathc != 1)
		errx(1, "expected one USB device controller");

	if (chdir("/sys/kernel/config/usb_gadget"))
		err(1, "USB configfs");
	directory("charge");
	if (chdir("charge"))
		err(1, "charge");
	/* Same Linux composite gadget ID as the development image, no serial. */
	attribute("idVendor", "0x1d6b");
	attribute("idProduct", "0x0104");
	directory("strings/0x409");
	attribute("strings/0x409/manufacturer", "SmokeMainline");
	attribute("strings/0x409/product", "Mi Pad Charging");
	/* Inherit MaxPower from the kernel. USB core applies it at SET_CONFIGURATION. */
	directory("configs/c.1");
	directory("functions/ffs.charge");
	/* configfs resolves the target at link creation against the caller's cwd. */
	if (symlink("functions/ffs.charge", "configs/c.1/ffs.charge") && errno != EEXIST)
		err(1, "link charge function");
	if (mount("charge", runtime, "functionfs", MS_NODEV | MS_NOSUID | MS_NOEXEC, NULL))
		err(1, "functionfs");
	dir = open(runtime, O_RDONLY | O_DIRECTORY);
	if (dir < 0)
		err(1, "%s", runtime);
	ep0 = openat(dir, "ep0", O_RDWR);
	if (ep0 < 0)
		err(1, "ep0");
	close(dir);
	describe(ep0);
	attribute("UDC", strrchr(udcs.gl_pathv[0], '/') + 1);
	globfree(&udcs);
	if (setgroups(0, NULL) || setgid(user->pw_gid) || setuid(user->pw_uid))
		err(1, "drop privileges");

	/* Closing ep0 disconnects FunctionFS. Block until an event, never poll. */
	for (;;) {
		struct usb_functionfs_event event;
		ssize_t n = read(ep0, &event, sizeof(event));

		if (n < 0 && (errno == EINTR || errno == EIDRM))
			continue;
		if (n != sizeof(event))
			errx(1, "lost FunctionFS control endpoint");
		if (event.type == FUNCTIONFS_SETUP) {
			/* No class or vendor protocol. Opposite direction stalls EP0. */
			char unused = 0;
			if (event.u.setup.bRequestType & USB_DIR_IN)
				n = read(ep0, &unused, 1);
			else
				n = write(ep0, &unused, 1);
			if (n < 0 && errno != EL2HLT && errno != EIDRM && errno != EINTR)
				err(1, "reject setup");
		}
	}
}
