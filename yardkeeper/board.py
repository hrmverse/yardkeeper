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
MAX_CLAIMS = 200
MAX_CLAIMS_PER_OWNER = 20
MAX_PRESENCE = 2000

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
    existed = os.path.isdir(home_dir())
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    # makedirs leaves an existing folder's mode alone; only tighten a folder that is ours
    if os.name == "nt":
        if not existed and not real(home_dir()).startswith(real(os.environ.get("USERPROFILE", "~"))):
            # mode bits do nothing here, and a folder outside the profile may be open to other users
            import subprocess
            subprocess.run(["icacls", home_dir(), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:(OI)(CI)F"],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    elif not existed or os.stat(home_dir()).st_uid == os.getuid():
        os.chmod(home_dir(), 0o700)


def append_line(name, text, max_bytes=8 * 2**20):
    """Append one line to a log in the home folder. A log past max_bytes is renamed, never
    deleted (audit trails must survive), so no log grows without limit in one file."""
    private_home()
    path = os.path.join(home_dir(), name)
    try:
        if os.path.getsize(path) > max_bytes:
            os.replace(path, f"{path}.{int(time.time())}")
    except OSError:
        pass
    with open(path, "a") as fh:
        fh.write(text + "\n")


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
    for attempt in range(40):  # Windows refuses to replace a file another process has open
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 39:
                raise
            time.sleep(0.05)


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
    home = real(os.path.expanduser("~"))
    # a claim keeps a path out of cleanup, so a broad one would block everything for everyone:
    # the root, a home, and the folder that holds a person's projects are refused
    if (path in ("/", "/Users", "/home", home, os.path.dirname(home)) or os.path.dirname(path) == path
            or not os.path.isabs(path) or os.path.dirname(path) == home or len(path) > 1000):
        raise ValueError("a claim must name a specific folder inside a project, not a home, the root "
                         "or a folder directly under home")
    owner = clean(owner, 80)
    hours = max(0.0, min(float(hours), MAX_CLAIM_HOURS))
    with locked("claims"):
        live = [c for c in claims(strict=True) if not (c["path"] == path and c.get("owner") == owner)]
        if len(live) >= MAX_CLAIMS or sum(c.get("owner") == owner for c in live) >= MAX_CLAIMS_PER_OWNER:
            raise ValueError("too many active claims: release some first")
        live.append({"path": path, "owner": owner, "why": clean(why, 200),
                     "expires": time.time() + hours * 3600})
        write("claims.json", live)


def release(path, owner):
    path = real(path)
    owner = clean(owner, 80)
    with locked("claims"):
        before = claims(strict=True)
        kept = [c for c in before if not (c["path"] == path and c.get("owner") == owner)]
        write("claims.json", kept)
    return len(before) - len(kept)


def see(session_id, agent, cwd, now=None, wait=30.0, status="seen"):
    """Record that a session exists and where it works. Bounded, and only ever read as
    evidence of presence. A full board refuses newcomers rather than forgetting sessions
    that exist, because forgetting one could make its worktree look unused."""
    now = now or time.time()
    sid = clean(session_id, 80)
    if not sid or not os.path.isabs(str(cwd)):
        raise ValueError("a session needs an id and an absolute working folder")
    with locked("presence", wait):
        try:
            rows = read("presence.json", {})
        except ValueError:
            rows = {}
        rows = {k: v for k, v in (rows.items() if isinstance(rows, dict) else [])
                if isinstance(v, dict) and isinstance(v.get("seen"), (int, float)) and now - v["seen"] < 86400}
        if sid not in rows and len(rows) >= MAX_PRESENCE:
            raise ValueError("presence board is full")
        rows[sid] = {"agent": clean(agent, 30), "cwd": clean(cwd, 400), "seen": now, "status": status}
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
    "unmerged": "a worktree you appear to own holds work that is not merged: when it is finished, "
                "merge or push it and then remove the worktree",
    "dupe": "another session is running the same kind of heavy job right now; consider waiting a few minutes",
    "idle": "a server your session appears to have started has been idle for hours",
    "memory": "the machine is short of memory and your session uses a large share of it: if you can, run fewer "
              "workers at once, stop simulators, servers, browsers and watchers you started and are not using, "
              "and wait before starting anything heavy",
    "disk": "the machine is short of disk space: commit work worth keeping, merge or push finished branches, and "
            "remove your own finished worktrees and build output once their commits are safe (keep anything with "
            "unpushed work or files that cannot be rebuilt); start no new large worktrees until space is back",
    "load": "the machine is overloaded: cap your test and build workers at 2, run one heavy command at a time, "
            "start no new agents, worktrees or installs until load drops, and stop servers, simulators and "
            "browsers you are not using",
    "whose": "a finished worktree in a repository you work in has no known owner: is it yours?",
}
NO_DETAILS = {"memory", "disk", "load"}  # not an item in the scan, so there is nothing to show

# The only answers a session can give. Fixed words, so an answer never carries free text into a report.
ANSWERS = ("done", "mine", "not-mine", "still-needed", "nothing-running")
QUIET = {"mine": 24, "not-mine": 24 * 7, "still-needed": 24}  # hours an answer stops the same reminder
SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,80}")


def answer(session_id, item, word, now=None):
    """Record a session's answer to one notice."""
    session_id = clean(session_id, 80)
    if word not in ANSWERS:
        raise ValueError(f"answer must be one of: {', '.join(ANSWERS)}")
    if not re.fullmatch(r"[0-9a-f]{8}", str(item)) or not SAFE_ID.fullmatch(session_id):
        raise ValueError("unknown item or session")
    now = now or time.time()
    with locked("answers"):
        try:
            rows = read("answers.json", {})
        except ValueError:
            rows = {}
        rows = {k: v for k, v in rows.items() if isinstance(v, dict) and now - v.get("at", 0) < 7 * 86400}
        rows[f"{session_id}:{item}"] = {"session": session_id, "item": item, "answer": word, "at": now}
        if len(rows) > MAX_PRESENCE:
            rows = dict(sorted(rows.items(), key=lambda kv: kv[1]["at"])[-MAX_PRESENCE:])
        write("answers.json", rows)


def answers():
    """Answers from the last seven days, only well-formed rows."""
    try:
        rows = read("answers.json", {})
    except ValueError:
        return []
    now = time.time()
    return [v for v in (rows.values() if isinstance(rows, dict) else [])
            if isinstance(v, dict) and v.get("answer") in ANSWERS and now - v.get("at", 0) < 7 * 86400
            and re.fullmatch(r"[0-9a-f]{8}", str(v.get("item"))) and SAFE_ID.fullmatch(str(v.get("session")))]


def post(session_id, item, code, every_hours):
    """Queue a notice unless the same one was queued recently."""
    session_id = clean(session_id, 80)
    k = f"{session_id}:{item}"
    for a in answers():
        if f"{a['session']}:{a['item']}" == k and time.time() - a["at"] < QUIET.get(a["answer"], 0) * 3600:
            return False
    with locked():
        notices = read("notices.json", {})
        old = notices.get(k)
        if old and time.time() - old["at"] < every_hours * 3600:
            return False
        notices[k] = {"session": session_id, "item": item, "code": code, "at": time.time(), "delivered": False}
        write("notices.json", notices)
        return True


def take(session_id, wait=30.0):
    session_id = clean(session_id, 80)
    with locked("board", wait):
        notices = read("notices.json", {})
        mine = [n for n in notices.values() if n["session"] == session_id and not n["delivered"]]
        for n in mine:
            n["delivered"] = True
        if mine:
            write("notices.json", notices)
    who = f" --session {session_id}" if SAFE_ID.fullmatch(session_id) else ""
    out = []
    for n in mine:
        if n.get("code") not in PHRASES or not re.fullmatch(r"[0-9a-f]{8}", str(n.get("item"))):
            continue
        words = ("done|nothing-running" if n["code"] in ("memory", "load") else "done|still-needed" if n["code"] == "disk"
                 else "done|mine|not-mine|still-needed")
        details = "" if n["code"] in NO_DETAILS else f" Details: yardkeeper show {n['item']}."
        out.append(f"{PHRASES[n['code']]}.{details} Answer with: yardkeeper reply {n['item']} <{words}>{who}")
    return out


def may_stop_remind(session_id, every_hours, wait=30.0):
    """True when this session has pending notices and was not stopped for one recently.
    Records the time, so one session is held back at most once per period."""
    session_id = clean(session_id, 80)
    now = time.time()
    with locked("stops", wait):
        if not any(n["session"] == session_id and not n["delivered"] for n in read("notices.json", {}).values()):
            return False
        rows = {k: v for k, v in read("stops.json", {}).items() if now - v < max(every_hours, 1) * 3600}
        if session_id in rows:
            return False
        rows[session_id] = now
        write("stops.json", rows)
        return True


MAX_NOTES_PER_SESSION = 20


def note_text(text, limit=2000):
    """A person's note: printable characters and line breaks only."""
    return "".join(c if c.isprintable() or c == "\n" else " " for c in str(text).replace("\r\n", "\n"))[:limit].strip()


def post_note(session_id, text, now=None):
    """Queue a note from the person for one session. Bounded per session and in total."""
    session_id = clean(session_id, 80)
    text = note_text(text)
    if not text or not SAFE_ID.fullmatch(session_id):
        raise ValueError("a note needs text and a session")
    now = now or time.time()
    with locked("notes"):
        try:
            rows = read("notes.json", [])
        except ValueError:
            rows = []
        rows = [r for r in rows if isinstance(r, dict) and (not r.get("delivered") or now - r.get("at", 0) < 7 * 86400)]
        if sum(r["session"] == session_id and not r.get("delivered") for r in rows) >= MAX_NOTES_PER_SESSION:
            raise ValueError("that session already has 20 notes waiting")
        rows.append({"session": session_id, "text": text, "at": now, "delivered": False})
        write("notes.json", rows[-MAX_PRESENCE:])


def has_notes(session_id):
    try:
        rows = read("notes.json", [])
    except ValueError:
        return False
    return any(isinstance(r, dict) and r.get("session") == session_id and not r.get("delivered") for r in rows)


def take_notes(session_id, wait=30.0):
    session_id = clean(session_id, 80)
    with locked("notes", wait):
        try:
            rows = read("notes.json", [])
        except ValueError:
            return []
        mine = [r for r in rows if isinstance(r, dict) and r.get("session") == session_id and not r.get("delivered")]
        for r in mine:
            r["delivered"] = True
            r["delivered_at"] = time.time()
        if mine:
            write("notes.json", rows)
    return [note_text(r.get("text", "")) for r in mine]


WATCH_CODES = ("disk", "load")  # sent by `yardkeeper watch`, not by the scan, so the scan must not forget them


def drop_resolved(live_keys):
    now = time.time()
    with locked():
        notices = read("notices.json", {})
        write("notices.json", {k: v for k, v in notices.items() if k in live_keys or (
            v.get("code") in WATCH_CODES and now - v.get("at", 0) < 86400)})
