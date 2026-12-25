# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""`yardkeeper ui`: a small page on this machine that shows every agent session at a glance,
connects agents, and lets the person send a note to all or chosen sessions.

Boundaries:
- It listens on 127.0.0.1 only, answers only requests for its own address (a web page elsewhere
  cannot reach it through a renamed host), and every API call carries a random token that only the
  page it served knows. Writes also need a JSON body, which a plain cross-site form cannot send.
- A note is the person's own words, so it is free text. Because any program running as this user
  could start this server too, sending asks for the account password (unless the person set
  `ui_send_check = "none"`). The limit is the same as for approvals: a program that edits
  Yardkeeper's files directly is not stopped by this.
- It never deletes anything and never signals a process. It cleans up after itself: one page at a time
  (a second `yardkeeper ui` reopens the first), it closes itself after `ui_idle_minutes` without a
  request, and `yardkeeper ui --stop` asks the running page to close through its own token-gated API."""
import http.client
import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import agents, board, busy, config, sessions
from .gitinfo import GIT
from .system import free_bytes, load_per_core, memory_free_percent, processes, run, swap_used_percent, total_bytes

LABEL = {"claude-code": "Claude Code", "claude": "Claude Code", "cursor": "Cursor", "codex": "Codex",
         "antigravity": "Antigravity", "agy": "Antigravity", "gemini": "Gemini CLI"}
MAX_NOTE = 2000
MAX_BODY = 64 * 1024
TRIES = 3            # wrong passwords allowed per window
TRY_WINDOW = 300.0   # seconds


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


# ---- password

def check_password(password, sudo="/usr/bin/sudo", runner=subprocess.run):
    """True when the account password is right. Nothing is stored or logged."""
    if not password or len(password) > 1024:
        return False
    if sys.platform == "win32":
        from . import approval
        domain, user = approval.windows_identity()
        return approval.windows_logon(user, domain, password)
    if not os.path.exists(sudo):
        raise Refused(500, "sending needs sudo to check the password, and it is not installed")
    runner([sudo, "-k"], capture_output=True)
    if runner([sudo, "-n", "-v"], capture_output=True).returncode == 0:
        raise Refused(403, "sudo accepts this account without a password, so the password cannot prove a person "
                           "is sending. Remove the NOPASSWD rule, or set ui_send_check = \"none\" in config.toml")
    ok = runner([sudo, "-S", "-k", "-v", "-p", ""], input=password + "\n", capture_output=True, text=True).returncode == 0
    runner([sudo, "-k"], capture_output=True)  # leave nothing cached
    return ok


# ---- what the page shows

_branch_cache = {}
_agent_cache = []  # [time, rows]: asking `claude mcp get` takes about a second


def agent_rows(fresh=False):
    if fresh or not _agent_cache or time.time() - _agent_cache[0] > 60:
        rows = [{"key": a, "label": agents.LABELS[a], "connected": agents.connected(a), "hookable": a in agents.HOOKABLE}
                for a in agents.detect()]
        _agent_cache[:] = [time.time(), rows]
    return _agent_cache[1]


def where(cwd):
    """(repository folder name, branch) for a working folder, cached for a minute."""
    if not cwd:
        return "", ""
    hit = _branch_cache.get(cwd)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    top = run([*GIT, "-C", cwd, "rev-parse", "--show-toplevel"], timeout=5)
    branch = run([*GIT, "-C", cwd, "branch", "--show-current"], timeout=5)
    repo = os.path.basename(top.out.strip()) if top.rc == 0 else os.path.basename(cwd.rstrip("/"))
    value = (board.clean(repo, 80), board.clean(branch.out.strip(), 120) if branch.rc == 0 else "")
    _branch_cache[cwd] = (time.time(), value)
    return value


def state(cfg):
    procs = processes() or []
    live = sessions.all_sessions(cfg, procs)
    use = {r["id"]: r for r in busy.attribute(procs, live) if r["kind"] == "session" and r["id"]}
    snap = board.read("last_scan.json", None) or {}
    items = snap.get("items") or []
    said = {}
    for a in sorted(board.answers(), key=lambda a: a["at"]):
        said[a["session"]] = a["answer"]
    rows = []
    for s in live:
        if not s["id"]:
            continue
        repo, branch = where(s["cwd"])
        mine = [i for i in items if i.get("owner_id") == s["id"] and i["kind"] == "worktree"]
        u = use.get(s["id"])
        status = s["status"] if s["status"] in ("busy", "idle", "waiting") else "busy" if s["status"] in ("running", "shell") else "seen"
        label = LABEL.get(s["agent"], board.clean(s["agent"], 30))
        name = board.clean(s["name"], 80)
        if label != "Claude Code":  # other agents have no session names: say where it works, plus a short id
            name = f"{repo or 'session'} #{board.clean(s['id'], 80)[:4]}"
        rows.append({"id": s["id"], "agent": label, "name": name, "repo": repo, "branch": branch, "status": status,
                     "mem_gb": round(u["rss_kb"] / 2**20, 2) if u else None, "cpu": round(u["cpu"]) if u else None,
                     "procs": u["count"] if u else None,
                     "worktrees": len(mine), "finished": sum(i["tier"] == 2 for i in mine),
                     "unmerged": sum(i.get("merged") == "no" for i in mine),
                     "answer": said.get(s["id"], ""), "can_wake": False})
    rows.sort(key=lambda r: (-(r["mem_gb"] or 0), r["name"]))
    probe = cfg.roots[0] if cfg.roots else os.path.expanduser("~")
    return {"ts": time.time(),
            "machine": {"free": free_bytes(probe), "total": total_bytes(probe), "floor": cfg.floor_gb * 2**30,
                        "load": round(load_per_core() * (os.cpu_count() or 1), 1), "cores": os.cpu_count() or 1,
                        "max_load_per_core": cfg.max_load_per_core,
                        "swap": swap_used_percent(), "mem_free": memory_free_percent(),
                        "reclaim_safe": sum(i.get("bytes") or 0 for i in items if i.get("tier") == 1),
                        "reclaim_ask": sum(i.get("bytes") or 0 for i in items if i.get("tier") == 2)},
            "agents": agent_rows(),
            "sessions": rows, "send_check": cfg.ui_send_check}


# ---- notes from the person

def send(cfg, ids, text, password, tries, check=check_password):
    text = str(text or "").strip()
    ids = [str(i) for i in (ids or []) if isinstance(i, str)]
    if not text:
        raise Refused(400, "write a note first")
    if len(text) > MAX_NOTE:
        raise Refused(400, f"a note can be at most {MAX_NOTE} characters")
    if not ids:
        raise Refused(400, "pick at least one session")
    known = {s["id"] for s in sessions.all_sessions(cfg, processes() or []) if s["id"]}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise Refused(409, "a picked session has ended; refresh and pick again")
    if cfg.ui_send_check != "none":
        now = time.time()
        tries[:] = [t for t in tries if now - t < TRY_WINDOW]
        if len(tries) >= TRIES:
            raise Refused(429, "too many wrong passwords; wait five minutes")
        if not check(str(password or "")):
            tries.append(now)
            raise Refused(403, "password not accepted, so nothing was sent")
    for sid in ids:
        board.post_note(sid, text)
    return len(ids)


# ---- server

def page(token):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html"), encoding="utf-8") as fh:
        return fh.read().replace("__TOKEN__", token)


def make_handler(token, port_ref, check=check_password, hooks=None):
    hooks = hooks or {}
    tries = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "yardkeeper"
        sys_version = ""

        def log_message(self, *args):  # nothing about requests is written anywhere
            pass

        def reply(self, status, body, kind="application/json"):
            data = body if isinstance(body, bytes) else (json.dumps(body) if kind == "application/json" else body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def gate(self, need_token=True):
            if self.headers.get("Host") not in (f"127.0.0.1:{port_ref[0]}", f"localhost:{port_ref[0]}"):
                raise Refused(421, "wrong host")
            if need_token and not secrets.compare_digest(self.headers.get("X-Yardkeeper-Token", ""), token):
                raise Refused(403, "missing or wrong token")

        def body(self):
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                raise Refused(415, "send JSON")
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise Refused(413, "too large")
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise Refused(400, "not JSON")
            if not isinstance(data, dict):
                raise Refused(400, "not an object")
            return data

        def do_GET(self):
            try:
                path, _, query = self.path.partition("?")
                if path == "/":
                    self.gate(need_token=False)
                    if not secrets.compare_digest(query, "t=" + token):
                        raise Refused(403, "open the link printed by `yardkeeper ui`")
                    return self.reply(200, page(token), "text/html")
                self.gate()
                hooks.get("touch", lambda: None)()
                cfg = config.load()
                if path == "/api/state":
                    return self.reply(200, state(cfg))
                if path == "/api/connect":
                    agent = query.removeprefix("agent=")
                    if agent not in agents.LABELS:
                        raise Refused(400, "unknown agent")
                    return self.reply(200, {"agent": agents.LABELS[agent],
                                            "changes": [s.what for s in agents.steps(agent, agent in agents.HOOKABLE)]})
                raise Refused(404, "not found")
            except Refused as exc:
                self.reply(exc.status, {"error": str(exc)})
            except Exception as exc:
                self.reply(500, {"error": board.clean(f"{type(exc).__name__}: {exc}", 300)})

        def do_POST(self):
            try:
                self.gate()
                hooks.get("touch", lambda: None)()
                data = self.body()
                cfg = config.load()
                if self.path == "/api/stop":
                    self.reply(200, {"stopping": True})
                    return hooks.get("stop", lambda: None)()
                if self.path == "/api/send":
                    with lock:
                        n = send(cfg, data.get("sessions"), data.get("text"), data.get("password"), tries, check)
                    return self.reply(200, {"sent": n})
                if self.path == "/api/connect":
                    agent = str(data.get("agent", ""))
                    if agent not in agents.LABELS:
                        raise Refused(400, "unknown agent")
                    said = []
                    failed = agents.connect(agent, agent in agents.HOOKABLE, said.append)
                    agent_rows(fresh=True)  # the page reloads right after this
                    return self.reply(200 if not failed else 500, {"lines": [board.clean(s, 300) for s in said],
                                                                   "failed": failed})
                raise Refused(404, "not found")
            except Refused as exc:
                self.reply(exc.status, {"error": str(exc)})
            except Exception as exc:
                self.reply(500, {"error": board.clean(f"{type(exc).__name__}: {exc}", 300)})

    return Handler


FILE = "ui.json"
WATCH_EVERY = 15.0  # seconds between looks at how long the page has been unused


def running():
    """The page that is already open: (port, token), or None. A record left by a page that died is removed."""
    try:
        rec = board.read(FILE, None)
    except ValueError:
        rec = None
    if isinstance(rec, dict) and isinstance(rec.get("port"), int) and isinstance(rec.get("token"), str):
        try:
            if call(rec["port"], rec["token"], "GET", "/api/state").status == 200:
                return rec["port"], rec["token"]
        except (OSError, http.client.HTTPException):
            pass
    forget()
    return None


def forget(pid=None):
    """Remove the record of an open page (only ours, when a pid is given)."""
    try:
        rec = board.read(FILE, None) or {}
        if pid is None or rec.get("pid") == pid:
            os.remove(os.path.join(board.home_dir(), FILE))
    except (OSError, ValueError, AttributeError):
        pass


def call(port, token, method, path, timeout=3):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {"X-Yardkeeper-Token": token, "Content-Type": "application/json"}
        conn.request(method, path, body=b"{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        resp.read()
        return resp
    finally:
        conn.close()


def stop_running(say=lambda text: print(text, flush=True)):
    """Ask the open page to close. Nothing is signalled: the page closes itself."""
    found = running()
    if not found:
        say("No page is open.")
        return 0
    try:
        call(found[0], found[1], "POST", "/api/stop")
    except (OSError, http.client.HTTPException) as exc:
        say(f"The page did not answer: {board.clean(exc, 120)}")
        return 1
    say("The page is closing.")
    return 0


def serve(port=0, open_browser=True, say=lambda text: print(text, flush=True), check=check_password,
          idle_minutes=None, reuse=True):
    if idle_minutes is None:
        idle_minutes = config.load().ui_idle_minutes
    found = running() if reuse else None
    if found:
        url = f"http://127.0.0.1:{found[0]}/?t={found[1]}"
        say(f"Yardkeeper is already open at {url}\nClose it with: yardkeeper ui --stop")
        if open_browser:
            import webbrowser
            webbrowser.open(url)
        return 0
    token = secrets.token_urlsafe(24)
    port_ref = [port]
    last = [time.monotonic()]
    stop = threading.Event()
    box = []
    hooks = {"touch": lambda: last.__setitem__(0, time.monotonic()),
             "stop": lambda: threading.Thread(target=lambda: box and box[0].shutdown(), daemon=True).start()}
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(token, port_ref, check, hooks))
    except OSError as exc:
        say(f"Cannot listen on port {port}: {exc.strerror}. Leave out --port to use any free one.")
        return 1
    box.append(httpd)
    port_ref[0] = httpd.server_address[1]
    board.write(FILE, {"pid": os.getpid(), "port": port_ref[0], "token": token, "at": time.time()})
    url = f"http://127.0.0.1:{port_ref[0]}/?t={token}"
    idle = f"; it closes itself after {idle_minutes:g} minutes unused" if idle_minutes else ""
    say(f"Yardkeeper is open at {url}\nKeep this window open; press Ctrl+C to close it{idle}.")

    def watchdog():
        while not stop.wait(WATCH_EVERY):
            if idle_minutes and time.monotonic() - last[0] > idle_minutes * 60:
                say(f"Closed: no request for {idle_minutes:g} minutes. Run yardkeeper ui to open it again.")
                httpd.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    if open_browser:
        import webbrowser
        threading.Timer(0.3, webbrowser.open, (url,)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        forget(os.getpid())
    return 0


def note_id(session_id, text, at):
    return hashlib.sha256(f"{session_id}\0{text}\0{at}".encode()).hexdigest()[:12]
