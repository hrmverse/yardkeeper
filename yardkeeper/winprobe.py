# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Windows helper: print every process's working directory, executable and open files
as a JSON list. It runs as its own process because psutil's open_files() can block
forever on some Windows handles, and only a separate process can be given a deadline."""
import json
import os
import sys


def main():
    try:
        import psutil
    except ImportError:
        return 2
    paths, me = [], os.getpid()
    for p in psutil.process_iter():
        if p.pid == me:
            continue
        for get in (p.cwd, p.exe):
            try:
                paths.append(get())
            except (psutil.Error, OSError):
                continue
        try:
            paths += [f.path for f in p.open_files()]
        except (psutil.Error, OSError):
            continue
    sys.stdout.write(json.dumps([x for x in paths if isinstance(x, str) and x]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
