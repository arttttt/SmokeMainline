/* SPDX-License-Identifier: GPL-2.0-only */
/* BusyBox reboot cannot pass the Tegra bootloader restart reason. */
#include <asm/unistd.h>
#include <linux/reboot.h>

	.syntax unified
	.arm
	.text
	.global _start
	.type _start, %function
_start:
	ldr	r0, =LINUX_REBOOT_MAGIC1
	ldr	r1, =LINUX_REBOOT_MAGIC2
	ldr	r2, =LINUX_REBOOT_CMD_RESTART2
	adr	r3, reason
	mov	r7, #__NR_reboot
	svc	#0

	/* A successful restart never returns. */
	mov	r0, #1
	mov	r7, #__NR_exit
	svc	#0
	.size _start, . - _start
reason:
	.asciz "bootloader"
	.section .note.GNU-stack,"",%progbits
