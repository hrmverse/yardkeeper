# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Discover running coding agents. Adapters are best-effort: a missing session
never makes anything safer to delete, because process usage is checked anyway."""
import glob
import json
import os

from .config import real

OTHER_AGENTS = ("codex", "aider", "gemini", "opencode", "cursor-agent", "goose")


def claude_sessions(claude_dir):
    found = []
    # Only the *.json records. The directory also holds key files, which are never opened.
    for f in glob.glob(os.path.join(real(claude_dir), "sessions", "*.json")):
        try:
            with open(f) as fh:
                d = json.load(fh)
            pid = int(d["pid"])
            os.kill(pid, 0)
        except PermissionError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            continue
        found.append({"agent": "claude-code", "pid": pid, "id": str(d.get("sessionId", "")),
                      "name": str(d.get("name", pid)), "status": str(d.get("status", "?")),
                      "cwd": real(str(d.get("cwd", "/")))})
    return found


def other_sessions(procs):
    found = []
    for p in procs or []:
        exe = os.path.basename(p["command"].split()[0])
        if exe in OTHER_AGENTS:
            found.append({"agent": exe, "pid": p["pid"], "id": "", "name": f"{exe}-{p['pid']}",
                          "status": "running", "cwd": None})
    return found


def owner_of(path, sessions, lock_reason=""):
    """(session, how) for the session responsible for a path, if there is evidence."""
    for s in sessions:
        if s["id"] and f"/{s['id']}/" in path + "/":
            return s, "created in its scratch folder"
    for s in sessions:
        if lock_reason and f"pid {s['pid']}" in lock_reason:
            return s, "holds the lock"
    inside = [s for s in sessions if s["cwd"] and s["cwd"] != "/" and
              (path + "/").startswith(s["cwd"] + "/") and os.path.isdir(os.path.join(s["cwd"], ".git"))]
    if len(inside) == 1:
        return inside[0], "only session in this repository"
    return None, ""
