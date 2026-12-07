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


def windows_logon(user, domain, password):
    """True if Windows accepts this account password (nothing is stored)."""
    import ctypes
    token = ctypes.c_void_p()
    ok = ctypes.windll.advapi32.LogonUserW(user, domain, password, 3, 0, ctypes.byref(token))  # network logon
    if ok:
        ctypes.windll.kernel32.CloseHandle(token)
    return bool(ok)


def windows_identity():
    """(domain, user) of the account this process runs as, read from the process token. The
    environment (USERNAME, USERDOMAIN) is not used: a caller could set it to another account."""
    import ctypes
    size = ctypes.c_ulong(512)
    buf = ctypes.create_unicode_buffer(512)
    if not ctypes.windll.secur32.GetUserNameExW(2, buf, ctypes.byref(size)):  # NameSamCompatible
        raise NotAPerson("cannot tell which account this is")
    domain, _, user = buf.value.partition("\\")
    if not user:
        raise NotAPerson("cannot tell which account this is")
    return domain, user


def prove_person_windows(isatty, ask=None, logon=windows_logon, identity=None):
    """Windows has no sudo: ask for the account password at the console and check it."""
    import getpass
    if not isatty():
        raise NotAPerson("approval needs a person at a terminal: open a terminal window yourself and run the same command there")
    ask = ask or (lambda: getpass.getpass("Enter your Windows account password to approve removals: "))
    domain, user = (identity or windows_identity)()
    password = ask()
    if not password or not logon(user, domain, password):
        raise NotAPerson("password not accepted (an account with no password cannot approve removals)")


def prove_person(run=subprocess.run, isatty=lambda: sys.stdin.isatty() and sys.stdout.isatty(),
                 sudo=SUDO):
    if sys.platform == "win32":
        return prove_person_windows(isatty)
    if not isatty():
        raise NotAPerson("approval needs a person at a terminal: open a terminal window yourself and run the same command there")
    if not os.path.exists(sudo):
        raise NotAPerson("approval needs sudo, which is not installed here")
    run([sudo, "-k"], capture_output=True)
    if run([sudo, "-n", "-v"], capture_output=True).returncode == 0:
        raise NotAPerson("sudo accepts you without a password on this machine, so Yardkeeper cannot tell a person from a program."
                         "To use approvals, remove the NOPASSWD line from your sudo settings (run: sudo visudo)")
    print("Enter your account password to approve removals.")
    if run([sudo, "-v", "-p", "Password: "]).returncode != 0:
        raise NotAPerson("password not accepted, so nothing was removed. Run the command again to retry")
    run([sudo, "-k"], capture_output=True)  # leave nothing cached for others to reuse
