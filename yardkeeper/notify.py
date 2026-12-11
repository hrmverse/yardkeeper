# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Tell the person at the machine. The text reaches the notification centre, so it travels
as an argument and is never part of a script."""
import shutil
import sys
import time

from . import board
from .system import run


def command(text, platform=None):
    platform = platform or sys.platform
    if platform == "darwin":
        return ["osascript", "-e", "on run argv", "-e",
                'display notification (item 1 of argv) with title "Yardkeeper"', "-e", "end run", text]
    if platform.startswith("linux") and shutil.which("notify-send"):
        return ["notify-send", "Yardkeeper", text]
    return None


def tell(lines, every_hours):
    """One notification, at most once per period. Numbers change every hour, so they do not
    count as news; a new kind of line does."""
    kinds = sorted({"".join(c for c in line if not c.isdigit()) for line in lines})
    last = board.read("notified.json", {})
    if not set(kinds) - set(last.get("kinds", [])) and time.time() - last.get("at", 0) < every_hours * 3600:
        return False
    argv = command(board.clean("; ".join(lines), 220) + ". See ~/.yardkeeper/report.txt")
    if not argv or run(argv, timeout=10).rc != 0:
        return False
    board.write("notified.json", {"at": time.time(), "kinds": kinds})
    return True
