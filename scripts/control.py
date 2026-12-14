#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Send one command to the SmokeMainline test init over its USB CDC ACM port."""

import argparse
import os
import re
import secrets
import select
import sys
import termios
import time
import tty

TIMEOUTS = {"ping": 5, "status": 5, "log": 5, "fastboot": 5, "touch": 65,
            "gpu": 20, "gpu-trace": 35, "gpu-stages": 35, "mesa": 25, "mesa-display": 25,
            "mesa-show": 15, "mesa-info": 5, "mesa-stop": 10, "panel-wake": 10,
            "panel-light": 5, "panel-cycle": 10, "panel-restore": 5}
COMMANDS = tuple(TIMEOUTS)


def exchange(fd, serial, command, timeout):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", serial) or command not in COMMANDS:
        raise ValueError("Invalid serial or command")
    tag = secrets.token_hex(4)
    prefix = f"SMOKE1 {tag} ".encode()
    message = f"\nSMOKE1 {serial} {tag} {command}\n".encode()
    if os.write(fd, message) != len(message):
        raise OSError("Incomplete USB request")
    deadline = time.monotonic() + timeout
    pending = b""
    result = []
    while True:
        wait = deadline - time.monotonic()
        if wait <= 0 or not select.select([fd], [], [], wait)[0]:
            raise TimeoutError("No complete reply from the test init")
        block = os.read(fd, 4096)
        if not block:
            raise OSError("USB disconnected before acknowledgement")
        *lines, pending = (pending + block).split(b"\n")
        if len(pending) > 16384:
            raise ValueError("Oversized USB response line")
        for line in lines:
            if not line.startswith(prefix):
                continue  # Kernel output or a reply to an earlier request.
            reply = line[len(prefix):].rstrip(b"\r").decode("utf-8", "replace")
            if reply == "ok":
                return result
            if reply.startswith("error "):
                details = "\n".join(result + ["Device rejected request: " + reply[6:]])
                raise ValueError(details)
            if reply.startswith("data "):
                result.append(reply[5:])


def request(port, serial, command, timeout=None):
    if timeout is None:
        timeout = TIMEOUTS.get(command, 5)
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        original = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            return exchange(fd, serial, command, timeout)
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, original)
            except (OSError, termios.error):
                pass  # The device can leave USB after acknowledging fastboot.
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", required=True, help="USB ACM device path")
    parser.add_argument("--serial", required=True, help="Tablet serial from fastboot")
    parser.add_argument("--timeout", type=float, default=None, help="Reply timeout in seconds")
    parser.add_argument("command", choices=COMMANDS)
    args = parser.parse_args()
    if args.timeout is None:
        args.timeout = TIMEOUTS[args.command]
    if not 0 < args.timeout <= 300:
        parser.error("--timeout must be in (0, 300]")
    try:
        for line in request(args.port, args.serial, args.command, args.timeout):
            print(line)
    except (OSError, ValueError, termios.error) as error:
        sys.exit(f"control: {error}")


if __name__ == "__main__":
    main()
