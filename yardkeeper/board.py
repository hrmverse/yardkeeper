# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The coordination board: claims that protect paths, and notices to sessions.
Plain files, so any agent or script can take part."""
import contextlib
import json
import os
import re
import time

from .config import home_dir, real


MAX_CLAIM_HOURS = 72.0

if os.name == "nt":
    import msvcrt

    def try_lock(fh):
        fh.seek(0)  # locking past the end of the file is allowed, so nothing is written
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:  # held by someone else
            raise BlockingIOError(str(exc))
else:
    import fcntl

    def try_lock(fh):
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)


def private_home():
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    os.chmod(home_dir(), 0o700)  # makedirs leaves an existing folder's mode alone


@contextlib.contextmanager
def locked(name="board", wait=30.0):
    """A stuck holder must not hang every other caller (the hook has a 5 s budget)."""
    private_home()
    with open(os.path.join(home_dir(), name + ".lock"), "w") as fh:
        deadline = time.monotonic() + wait
        while True:
            try:
                try_lock(fh)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{name} is locked by another process")
                time.sleep(0.05)
        yield


def read(name, default):
    try:
        with open(os.path.join(home_dir(), name)) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    # a corrupt file raises: silently forgetting claims would be unsafe


def write(name, data):
    private_home()
    target = os.path.join(home_dir(), name)
    tmp = f"{target}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def claims(strict=False):
    """Active claims. A damaged file stops anything destructive (strict) but must not
    stop reporting forever; rows that are not well formed are ignored."""
    now = time.time()
    try:
        rows = read("claims.json", [])
    except ValueError:
        if strict:
            raise
        return []
    return [c for c in rows if isinstance(c, dict) and isinstance(c.get("path"), str)
            and isinstance(c.get("expires"), (int, float)) and c["expires"] > now]


def claim(path, owner, why, hours):
    path = real(path)
    home = os.path.expanduser("~")
    if (path in ("/", "/Users", "/home", home, os.path.dirname(home)) or os.path.dirname(path) == path
            or not os.path.isabs(path)):
        raise ValueError("a claim must name a specific folder, not a whole home or the root")
    hours = max(0.0, min(float(hours), MAX_CLAIM_HOURS))
    with locked("claims"):
        kept = [c for c in claims(strict=True) if not (c["path"] == path and c["owner"] == owner)]
        kept.append({"path": path, "owner": clean(owner, 80), "why": clean(why, 200),
                     "expires": time.time() + hours * 3600})
        write("claims.json", kept)


def release(path, owner):
    path = real(path)
    with locked("claims"):
        before = claims(strict=True)
        kept = [c for c in before if not (c["path"] == path and c["owner"] == owner)]
        write("claims.json", kept)
    return len(before) - len(kept)


def see(session_id, agent, cwd, now=None):
    """Record that a session exists and where it works. Bounded, and only ever read as
    evidence of presence."""
    now = now or time.time()
    sid = clean(session_id, 80)
    with locked("presence"):
        try:
            rows = read("presence.json", {})
        except ValueError:
            rows = {}
        rows = {k: v for k, v in (rows.items() if isinstance(rows, dict) else [])
                if isinstance(v, dict) and isinstance(v.get("seen"), (int, float)) and now - v["seen"] < 86400}
        rows[sid] = {"agent": clean(agent, 30), "cwd": clean(cwd, 400), "seen": now}
        for k in sorted(rows, key=lambda k: rows[k]["seen"])[:-200]:
            del rows[k]
        write("presence.json", rows)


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
    return [f"{PHRASES[n['code']]}. Details: yardkeeper show {n['item']}" for n in mine
            if n.get("code") in PHRASES and re.fullmatch(r"[0-9a-f]{8}", str(n.get("item")))]


def drop_resolved(live_keys):
    with locked():
        notices = read("notices.json", {})
        write("notices.json", {k: v for k, v in notices.items() if k in live_keys})
