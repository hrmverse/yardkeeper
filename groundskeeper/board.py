# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The coordination board: claims that protect paths, and notices to sessions.
Plain files, so any agent or script can take part."""
import contextlib
import fcntl
import json
import os
import re
import time

from .config import home_dir, real


@contextlib.contextmanager
def locked(name="board"):
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    with open(os.path.join(home_dir(), name + ".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def read(name, default):
    try:
        with open(os.path.join(home_dir(), name)) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    # a corrupt file raises: silently forgetting claims would be unsafe


def write(name, data):
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    target = os.path.join(home_dir(), name)
    tmp = f"{target}.{os.getpid()}.tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, target)


def claims():
    now = time.time()
    return [c for c in read("claims.json", []) if c["expires"] > now]


def claim(path, owner, why, hours):
    path = real(path)
    with locked("claims"):
        kept = [c for c in claims() if not (c["path"] == path and c["owner"] == owner)]
        kept.append({"path": path, "owner": owner, "why": why, "expires": time.time() + hours * 3600})
        write("claims.json", kept)


def release(path, owner):
    path = real(path)
    with locked("claims"):
        before = claims()
        kept = [c for c in before if not (c["path"] == path and c["owner"] == owner)]
        write("claims.json", kept)
    return len(before) - len(kept)


def clean(text, limit=300):
    """For anything shown to a person: no control characters, so nothing can forge
    report lines or repaint the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:limit]


# Notices reach another agent's context. They are built only from these fixed phrases
# and an item id, never from paths, branch names or anyone's free text.
PHRASES = {
    "removable": "finished work: a worktree you appear to own looks safe to remove",
    "held": "a worktree you appear to own is merged but still held",
}


def post(session_id, item, code, every_hours):
    """Queue a notice unless the same one was queued recently."""
    with locked():
        notices = read("notices.json", {})
        k = f"{session_id}:{item}"
        old = notices.get(k)
        if old and time.time() - old["at"] < every_hours * 3600:
            return False
        notices[k] = {"session": session_id, "item": item, "code": code, "at": time.time(), "delivered": False}
        write("notices.json", notices)
        return True


def take(session_id):
    with locked():
        notices = read("notices.json", {})
        mine = [n for n in notices.values() if n["session"] == session_id and not n["delivered"]]
        for n in mine:
            n["delivered"] = True
        if mine:
            write("notices.json", notices)
    return [f"{PHRASES[n['code']]}. Details: groundskeeper show {n['item']}" for n in mine
            if n.get("code") in PHRASES and re.fullmatch(r"[0-9a-f]{8}", str(n.get("item")))]


def drop_resolved(live_keys):
    with locked():
        notices = read("notices.json", {})
        write("notices.json", {k: v for k, v in notices.items() if k in live_keys})
