# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Proof that a person, not an agent, is asking for a removal.

An agent running as the same user can fake a terminal (a pty) and read every id the tool
prints, so a typed confirmation proves nothing. The one thing it cannot supply is the
account password. We make the person enter it: `sudo -k` forgets any cached login, then
`sudo -v` must prompt on the terminal and succeed. If sudo would not ask (a NOPASSWD
rule, or a refresh without a prompt), there is no boundary and we refuse.

Limit, stated plainly: an agent that can rewrite this tool or run `rm` itself is not
stopped by anything here. This stops agents that follow instructions, which is what the
skill and the notices are for."""
import os
import subprocess
import sys

SUDO = "/usr/bin/sudo"


class NotAPerson(Exception):
    pass


def prove_person(run=subprocess.run, isatty=lambda: sys.stdin.isatty() and sys.stdout.isatty(),
                 sudo=SUDO):
    if not isatty():
        raise NotAPerson("approval needs a person at a terminal")
    if not os.path.exists(sudo):
        raise NotAPerson("approval needs sudo, which is not installed here")
    run([sudo, "-k"], capture_output=True)
    if run([sudo, "-n", "-v"], capture_output=True).returncode == 0:
        raise NotAPerson("sudo accepts you without a password here, so it cannot prove a person is present; "
                         "remove the NOPASSWD rule to use approvals")
    print("Enter your account password to approve removals.")
    if run([sudo, "-v", "-p", "Password: "]).returncode != 0:
        raise NotAPerson("password not accepted")
    run([sudo, "-k"], capture_output=True)  # leave nothing cached for others to reuse
