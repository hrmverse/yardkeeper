# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Windows helper: print every process's working directory, executable and open files
as a JSON list. It runs as its own process because psutil's open_files() can block
forever on some Windows handles, and only a separate process can be given a deadline."""
import json
import os
import sys


# Accounts whose processes cannot be the user's own: refusing to read them says nothing
SYSTEM_ACCOUNTS = ("NT AUTHORITY\\", "NT SERVICE\\", "Window Manager\\", "Font Driver Host\\")


# Windows protects some of a user's own security and session processes from inspection. They
# cannot be a developer's shell or editor, so not being able to read them proves nothing.
PROTECTED_NAMES = ("defender", "msmpeng", "nissrv", "securityhealth", "mssense", "sense", "csrss", "smss",
                   "wininit", "services", "lsass", "winlogon", "registry", "system", "memory compression")


def main():
    try:
        import psutil
    except ImportError:
        return 2
    paths, me, unreadable, who = [], os.getpid(), 0, []
    for p in psutil.process_iter():
        if p.pid == me:
            continue
        denied = False
        for get in (p.cwd, p.exe):
            try:
                paths.append(get())
            except psutil.AccessDenied:
                denied = True
            except (psutil.Error, OSError):
                continue
        try:
            paths += [f.path for f in p.open_files()]
        except psutil.AccessDenied:
            denied = True
        except (psutil.Error, OSError):
            continue
        if denied:
            try:
                user = p.username()
            except (psutil.Error, OSError):
                user = None  # protected system processes hide even their owner: not a user's process
            try:
                name = p.name().lower()
            except (psutil.Error, OSError):
                name = ""
            if user and not user.startswith(SYSTEM_ACCOUNTS) and not name.startswith(PROTECTED_NAMES):
                unreadable += 1
                who.append(f"{p.name()}:{user}"[:80])  # e.g. an elevated terminal of this user: it may sit in the folder
    sys.stdout.write(json.dumps({"paths": [x for x in paths if isinstance(x, str) and x], "unreadable": unreadable, "unreadable_processes": who[:20]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
