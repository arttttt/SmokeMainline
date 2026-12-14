// SPDX-License-Identifier: GPL-2.0-only
/* Sample five separate contacts from an ARM EABI evdev fd, without libc. */
#include <asm/unistd.h>
#include <linux/input-event-codes.h>

struct event {
	unsigned int sec, usec;
	unsigned short type, code;
	int value;
};

static int io(int nr, int fd, void *buf, int size)
{
	register int r0 asm("r0") = fd;
	register void *r1 asm("r1") = buf;
	register int r2 asm("r2") = size;
	register int r7 asm("r7") = nr;

	asm volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory", "cc");
	return r0;
}

static char *decimal(char *end, unsigned int v)
{
	do {
		*--end = '0' + v % 10;
		v /= 10;
	} while (v);
	return end;
}

static int sample(void)
{
	struct event e;
	int x = 0, y = 0, down = 0, reported = 0, count = 0;

	while (io(__NR_read, 0, &e, sizeof(e)) == sizeof(e)) {
		/* Single-finger coordinates from input_mt_report_pointer_emulation. */
		if (e.type == EV_ABS && e.code == ABS_X)
			x = e.value;
		if (e.type == EV_ABS && e.code == ABS_Y)
			y = e.value;
		if (e.type == EV_KEY && e.code == BTN_TOUCH)
			down = e.value;
		if (e.type != EV_SYN)
			continue;
		if (e.code == SYN_DROPPED)
			return 1;
		if (e.code != SYN_REPORT)
			continue;
		if (down && !reported) {
			char line[24], *end = line + sizeof(line);
			char *p = end;

			*--p = '\n';
			p = decimal(p, y);
			*--p = ' ';
			p = decimal(p, x);
			if (io(__NR_write, 1, p, end - p) != end - p)
				return 1;
			count++;
		}
		if (!down && count == 5)
			return 0;
		reported = down;
	}
	return 1;
}

void _start(void)
{
	io(__NR_exit, sample(), 0, 0);
	__builtin_unreachable();
}
