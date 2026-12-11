# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Discover running coding agents. Adapters are best-effort: a missing session
never makes anything safer to delete, because process usage is checked anyway."""
import glob
import json
import os
import time

from . import board
from .config import real
from .system import norm, pid_alive

OTHER_AGENTS = ("codex", "aider", "gemini", "opencode", "cursor-agent", "goose", "agy")


def claude_sessions(claude_dir):
    found = []
    # Only the *.json records. The directory also holds key files, which are never opened.
    for f in glob.glob(os.path.join(real(claude_dir), "sessions", "*.json")):
        try:
            with open(f) as fh:
                d = json.load(fh)
            pid = int(d["pid"])
            if not pid_alive(pid):
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        found.append({"agent": "claude-code", "pid": pid, "id": str(d.get("sessionId", "")),
                      "name": str(d.get("name", pid)), "status": str(d.get("status", "?")),
                      "cwd": real(str(d.get("cwd", "/")))})
    return found


def presence_sessions(max_age_hours=12.0):
    """Sessions that announced themselves through a hook or the MCP server (Cursor and any
    other agent). They add evidence about who works where; they never make a deletion safer."""
    now = time.time()
    out = []
    try:
        rows = board.read("presence.json", {})
    except ValueError:
        return []
    for sid, r in (rows.items() if isinstance(rows, dict) else []):
        if not (isinstance(r, dict) and isinstance(r.get("seen"), (int, float)) and isinstance(r.get("cwd"), str)):
            continue
        if now - r["seen"] > max_age_hours * 3600:
            continue
        out.append({"agent": str(r.get("agent", "agent"))[:30], "pid": 0, "id": str(sid), "name": f"{r.get('agent', 'agent')}-{str(sid)[:6]}",
                    "status": "idle" if r.get("status") == "idle" else "seen", "cwd": real(r["cwd"])})
    return out


def all_sessions(cfg, procs):
    """Claude sessions, presence announcements and recognised agent processes, one entry per id."""
    seen, out = set(), []
    for s in claude_sessions(cfg.claude_dir) + presence_sessions() + other_sessions(procs):
        if s["id"] and s["id"] in seen:
            continue
        seen.add(s["id"])
        out.append(s)
    return out


def other_sessions(procs):
    found = []
    for p in procs or []:
        cmd = p["command"].strip()
        first = cmd[1:].split('"', 1)[0] if cmd.startswith('"') else cmd.split(None, 1)[0] if cmd else ""
        exe = os.path.basename(first.replace("\\", "/")).lower().removesuffix(".exe")
        if exe in OTHER_AGENTS:
            found.append({"agent": exe, "pid": p["pid"], "id": "", "name": f"{exe}-{p['pid']}",
                          "status": "running", "cwd": None})
    return found


def owner_of(path, sessions, lock_reason=""):
    """(session, how) for the session responsible for a path, if there is evidence."""
    for s in sessions:
        if len(s["id"]) >= 16 and f"/{s['id']}/" in norm(path) + "/":
            return s, "created in its scratch folder"
    for s in sessions:
        if lock_reason and f"pid {s['pid']}" in lock_reason:
            return s, "holds the lock"
    inside = [s for s in sessions if s["cwd"] and os.path.dirname(s["cwd"]) != s["cwd"] and
              (norm(path) + "/").startswith(norm(s["cwd"]) + "/") and os.path.exists(os.path.join(s["cwd"], ".git"))]
    if len(inside) == 1:
        return inside[0], "only session in this repository"
    return None, ""
