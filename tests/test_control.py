# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real init command loop over a local pseudo-terminal."""
from pathlib import Path
import os
import pty
import subprocess
import sys
import termios
import tty
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import control


class ControlTests(unittest.TestCase):
    def setUp(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.port = os.ttyname(slave)
        tty.setraw(slave, termios.TCSANOW)
        self.master = master

    def test_commands_and_target_check(self):
        server = subprocess.Popen(
            ["sh", "-c", '. "$1"; serial=TEST1234; serve', "init", SCRIPTS / "control"],
            stdin=self.master, stdout=self.master)
        self.addCleanup(server.wait, 2)
        self.addCleanup(server.terminate)
        os.write(self.master, b"[ 1.0] console enabled\nSMOKE1 00000000 error target\n")
        self.assertEqual(control.request(self.port, "TEST1234", "ping"), ["pong"])
        with self.assertRaisesRegex(ValueError, "target"):
            control.request(self.port, "OTHER", "ping")
        self.assertEqual(control.request(self.port, "TEST1234", "ping"), ["pong"])

    def test_bad_request_does_not_send_a_command(self):
        for serial, action in [("A\nB", "ping"), ("A", "sh"), ("", "status")]:
            with self.subTest(serial=serial, action=action), self.assertRaises(ValueError):
                control.request(self.port, serial, action)
        with self.assertRaises(TimeoutError):
            control.request(self.port, "OFFLINE", "ping", 0.02)

    def test_unknown_command_and_extra_arguments(self):
        inp = ("SMOKE1 TEST1234 00000001 fastboot extra\n"
               "SMOKE1 TEST1234 00000002 unknown\n"
               "SMOKE1 TEST1234 00000003 ping\n")
        output = subprocess.check_output(
            ["sh", "-c", '. "$1"; serial=TEST1234; serve', "init", SCRIPTS / "control"],
            input=inp, text=True)
        self.assertEqual(output.split(), "SMOKE1 00000002 error command "
                         "SMOKE1 00000003 data pong SMOKE1 00000003 ok".split())
