// SPDX-License-Identifier: GPL-2.0-only
/* ARM EABI. The init opens watchdog0 on stdout exclusively for this child. */
#include <asm/unistd.h>
#include <linux/watchdog.h>

static int call(int nr, long a, long b, long c)
{
	register long r0 asm("r0") = a, r1 asm("r1") = b, r2 asm("r2") = c;
	register long r7 asm("r7") = nr;

	asm volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory", "cc");
	return r0;
}

static int serve(void)
{
	const long delay[2] = { 5, 0 };
	int seconds = 30;

	if (call(__NR_ioctl, 1, WDIOC_SETTIMEOUT, (long)&seconds) < 0 ||
	    seconds != 30) {
		/* Do not leave an unexpected timeout armed after a setup error. */
		call(__NR_write, 1, (long)"V", 1);
		return 1;
	}

	for (;;) {
		if (call(__NR_ioctl, 1, WDIOC_KEEPALIVE, 0) < 0)
			return 2;
		call(__NR_nanosleep, (long)delay, 0, 0);
	}
}

void _start(void)
{
	call(__NR_exit, serve(), 0, 0);
	__builtin_unreachable();
}
