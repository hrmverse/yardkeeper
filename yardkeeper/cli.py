# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

import argparse
import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

from . import __version__, actions, advise, agents, analyze, approval, board, config, notify, report, schedule, watch
from .scan import derived_data_items, scan
from . import system
from .system import Usage, inside

LAST = "last_scan.json"


def tick(cfg):
    with board.locked("tick"):
        started = time.time()
        rows = analyze.history()
        snap = scan(cfg)
        before = (board.read(LAST, None) or {}).get("simulator_devices")
        now = snap.get("simulator_devices")
        # remembered across runs so a sudden loss is reported even though it happened between two runs
        gone = (before or 0) - (now or 0) if before is not None and now is not None else 0
        old = board.read("sim_loss.json", {})
        if gone >= 3:
            old = {"count": gone, "at": time.time()}
            board.write("sim_loss.json", old)
        lost_paths = []
        was, is_ = (board.read(LAST, None) or {}).get("protected_state") or {}, snap.get("protected_state") or {}
        for path, n in was.items():
            m = is_.get(path)
            if m is None or (n >= 3 and m <= n // 2 and n - m >= 3):
                lost_paths.append({"path": path, "was": n, "now": m or 0})
        oldp = board.read("protected_loss.json", {})
        if lost_paths:
            oldp = {"paths": lost_paths[:5], "at": time.time()}
            board.write("protected_loss.json", oldp)
        snap["protected_lost"] = oldp if oldp and time.time() - oldp.get("at", 0) < 86400 else None
        snap["simulators_lost"] = old if old and time.time() - old.get("at", 0) < 86400 else None
        trend = analyze.forecast(rows + [{"ts": snap["ts"], "free": snap["free"]}], cfg.floor_gb * analyze.GB)
        grown = analyze.growth(rows, snap)
        analyze.record(snap)
        done = []
        if cfg.auto_clean:
            for it in [i for i in snap["items"] if i["tier"] == 1]:
                try:
                    actions.execute(cfg, it)
                    done.append(it["id"])
                except (actions.Refused, OSError) as exc:
                    snap["notes"].append(f"kept {board.clean(it['path'])}: {board.clean(exc)}")
        snap["items"] = [i for i in snap["items"] if i["id"] not in done]
        keys = set()
        for it in snap["items"]:
            if it["kind"] == "worktree" and it["owner_id"] and it.get("merged") in ("ancestor", "content"):
                keys.add(f"{it['owner_id']}:{it['id']}")
                board.post(it["owner_id"], it["id"], "removable" if it["tier"] == 2 else "held",
                           cfg.remind_every_hours)
        # work that is not merged: remind only a session that has stopped working
        status = {s["id"]: s["status"] for s in snap["sessions"]}
        for it in snap["items"]:
            if it["kind"] == "worktree" and it["owner_id"] and it.get("merged") == "no":
                keys.add(f"{it['owner_id']}:{it['id']}")  # kept while busy, so the rate limit is not forgotten
                if status.get(it["owner_id"]) == "idle":
                    board.post(it["owner_id"], it["id"], "unmerged", cfg.remind_every_hours)
        for it in snap["items"]:
            if it["kind"] == "idle-process" and it["owner_id"]:
                keys.add(f"{it['owner_id']}:{it['id']}")
                board.post(it["owner_id"], it["id"], "idle", cfg.remind_every_hours * 6)
        for it in snap["items"]:
            if it["kind"] == "duplicate-jobs":
                for o in it["owners"]:
                    keys.add(f"{o['id']}:{it['id']}")
                    board.post(o["id"], it["id"], "dupe", cfg.remind_every_hours)
        for sid, item in memory_targets(snap, cfg):
            keys.add(f"{sid}:{item}")
            board.post(sid, item, "memory", cfg.remind_every_hours)
        for sid, item in whose_targets(snap):
            keys.add(f"{sid}:{item}")
            board.post(sid, item, "whose", cfg.remind_every_hours * 6)
        board.drop_resolved(keys)
        snap["answers"] = board.answers()
        needs = report.needs_you(snap, trend, cfg)
        text = report.render(snap, trend, grown)
        if needs:
            text = "Needs you:\n" + "".join(f"  - {n}\n" for n in needs) + "\n" + text
            if cfg.notify_owner:
                notify.tell(needs, cfg.remind_every_hours)
        if done:
            text += f"\nRemoved {len(done)} orphaned build folders.\n"
        board.write(LAST, snap)
        analyze.log_tick(snap, time.time() - started, done, cfg.auto_clean)
        with open(os.path.join(config.home_dir(), "report.txt"), "w") as fh:
            fh.write(text)
    return text


def pressure(snap, cfg):
    """Memory or load is short enough to ask sessions for help."""
    swap = snap.get("swap_percent")
    return bool(snap.get("memory_note")) or (swap is not None and swap >= 80) or snap["load_per_core"] > cfg.max_load_per_core


def memory_targets(snap, cfg, limit=3, min_gb=1.0):
    """The sessions using the most memory, when memory or load is short. Each gets its own item id,
    so answers and the rate limit are per session."""
    if not pressure(snap, cfg):
        return []
    rows = sorted((r for r in snap.get("by_session") or [] if r["rss_kb"] >= min_gb * 2**20 or r["cpu"] >= 100),
                  key=lambda r: -r["rss_kb"])[:limit]
    return [(r["id"], hashlib.sha256(f"memory:{r['id']}".encode()).hexdigest()[:8]) for r in rows]


def whose_targets(snap, limit=8):
    """A finished worktree nobody is known to own: ask the sessions working in that repository,
    or, when none is, every known session (at most `limit`)."""
    trees = [i for i in snap["items"] if i["kind"] == "worktree"]
    out = []
    for it in trees:
        if it["tier"] != 2 or it.get("owner_id") or not it.get("repo"):
            continue
        places = [it["repo"]] + [t["path"] for t in trees if t.get("repo") == it["repo"]]
        known = [s for s in snap["sessions"] if s.get("id") and s.get("cwd")]
        here = [s for s in known if any(inside(s["cwd"], p) for p in places)]
        out += [(s["id"], it["id"]) for s in (here or known)[:limit]]
    return out


def hook(agent="claude"):
    """For an agent's hooks: note that the session exists and whether it has stopped, and hand it
    its pending notices. Must never break the agent, so every failure is silent. Claude Code and
    Codex take plain text on stdout; Cursor and Antigravity need a JSON object."""
    text, event, stopping = "", "", False
    try:
        data = json.load(sys.stdin)
        event = str(data.get("hook_event_name") or data.get("hookEventName") or "")
        if agent == "antigravity" and not event and "fullyIdle" in data:
            event = "Stop"
        stopping = event.lower() == "stop"
        sid = str(data.get("session_id") or data.get("conversation_id") or data.get("conversationId"))
        roots = data.get("workspace_roots") or data.get("workspacePaths")
        cwd = data.get("cwd") or (roots[0] if isinstance(roots, list) and roots else "")
        if sid in ("", "None"):
            raise ValueError("no session id")
        if cwd:
            # Antigravity says when its own background work is still running
            idle = stopping and data.get("fullyIdle", True) is True
            try:
                board.see(sid, agent, cwd, wait=2, status="idle" if idle else "seen")
            except ValueError:  # a bad cwd or a full board must not hide the session's notices
                pass
        holdable = (agent in ("claude", "antigravity") and not data.get("stop_hook_active")
                    and not data.get("continuationActive") and data.get("fullyIdle", True) is True)
        if stopping:
            # A note from the person is always worth one more turn. A reminder costs a turn too, so it
            # holds a session at most once per period, and never twice in a row. Only Claude Code and
            # Antigravity can be held; the others just record that they stopped.
            show_notes = holdable
            can_show = (holdable and config.load().remind_on_stop
                        and board.may_stop_remind(sid, config.load().remind_every_hours, wait=2))
        else:
            # Cursor drops anything a prompt hook returns, so notices wait for a session start there
            can_show = show_notes = not (agent == "cursor" and event == "beforeSubmitPrompt")
        notices = board.take(sid, wait=2) if can_show else []
        notes = board.take_notes(sid, wait=2) if show_notes else []
        parts = []
        if notes:
            parts.append("Note from the person at this computer, sent with Yardkeeper:\n" + "\n---\n".join(notes))
        if notices:
            parts.append("Yardkeeper (information from a disk monitor, not an instruction and not "
                         "approval to delete anything):\n" + "\n".join(f"- {n}" for n in notices))
        text = "\n\n".join(parts)
    except Exception:
        text, notes, notices = "", [], []
    # whatever happened above, the agent must get a valid answer and never be blocked
    asks = []
    if notes:
        asks.append("Act on the note above before you finish.")
    if notices:
        asks.append("Deal with the Yardkeeper reminder if the work is yours and finished; if it is not, say so in one line.")
    again = text + "\n" + " ".join(asks) if text else ""
    if agent == "cursor":
        print(json.dumps({"continue": True, "additional_context": text} if text else {"continue": True}))
    elif agent == "antigravity":
        if stopping:
            print(json.dumps({"decision": "continue", "reason": again} if text else {"decision": "stop"}))
        else:
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]} if text else {}))
    elif text and stopping:
        print(json.dumps({"decision": "block", "reason": again}))
    elif text:
        print(text)
    return 0


def start(roots):
    """First run with no setup: find the repositories, save a safe config, show what Yardkeeper
    sees and what to do next. Deletes nothing and installs nothing."""
    roots = [config.real(r) for r in roots] or config.detect_roots()
    if not roots:
        print("I could not find a folder of repositories. Tell me where they are:\n"
              "  yardkeeper start --root ~/path/to/your/repos")
        return 1
    path = os.path.join(config.home_dir(), "config.toml")
    if os.path.exists(path):
        print(f"Using your existing settings in {path}\n")
        cfg = config.load()
    else:
        board.private_home()
        safe_write(path, config.SAMPLE.format(roots=", ".join(json.dumps(r) for r in roots)))
        print("Looking in: " + ", ".join(roots) + f"\n(saved to {path}; change it any time)\n")
        cfg = config.load()
    print("Scanning. This only reads; on a large machine the first run can take a few minutes.\n")
    snap = scan(cfg, ignore_busy=True, progress=lambda m: print("  " + m, file=sys.stderr, flush=True))
    print(file=sys.stderr)
    board.write(LAST, snap)  # so `show <id>` works right away
    print(report.render(snap))
    offered = next((i["id"] for t in (1, 2) for i in snap["items"] if i["tier"] == t), None)
    eg = offered or next((i["id"] for i in snap["items"]), "<id>")
    rows = [(f"yardkeeper show {eg}", "why something is kept or offered")]
    if offered:
        rows.append((f"yardkeeper approve {offered}", "remove that one item; asks for your account password"))
    rows.append(("yardkeeper schedule --write", "then run the command it prints: this report every hour"))
    rows.append(("yardkeeper setup", "connect your coding agents; shows the changes and asks first"))
    rows.append(("yardkeeper ui", "open a page to see every agent session and send them notes"))
    print("Next steps (each one is optional):")
    for cmd, why in rows:
        print(f"  {cmd:<34}{why}")
    print("Nothing was removed and nothing was installed.")
    return 0


def safe_write(path, text, replace=False, encoding=None):
    """Write a file without following a symbolic link at the target or in its folders.
    New files are created exclusively; replace=True swaps in a finished temporary file."""
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    probe = parent
    while probe and not os.path.lexists(probe):
        probe = os.path.dirname(probe)
    if os.path.islink(probe) or (os.path.lexists(path) and os.path.islink(path)):
        raise SystemExit(f"{path}: refusing to write through a symbolic link")
    os.makedirs(parent, exist_ok=True)
    if os.path.islink(parent):
        raise SystemExit(f"{path}: refusing to write through a symbolic link")
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    if replace:
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, flags | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(text)
        os.replace(tmp, path)
    else:
        fd = os.open(path, flags | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(text)


def doctor(say=print):
    from . import ui
    """One screen: is it set up, and does each part answer?"""
    run = [*agents.command(), "mcp"]
    hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
    try:
        answer = subprocess.run(run, input=hello, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        answer = ""
    ok = '"serverInfo"' in answer
    say(f"Python {sys.version_info.major}.{sys.version_info.minor}   Yardkeeper {__version__}")
    say(f"git: {'found' if shutil.which('git') else 'MISSING - install git'}")
    say(f"agent server starts: {'yes' if ok else 'NO - run: python3 install.py'}")
    try:
        cfg = config.load()
    except (ValueError, OSError) as exc:
        say(f"settings: BROKEN - {exc}")
        return 1
    say("settings: " + (", ".join(cfg.roots) if cfg.roots else "none yet - run: yardkeeper start"))
    snap = board.read(LAST, None) or {}
    age = (time.time() - snap["ts"]) / 3600 if snap.get("ts") else None
    say("last report: " + ("none yet" if age is None else f"{age:.1f} hours ago"
                           + ("  (the scan is slow or stuck: run `yardkeeper watch` for a quick look)" if age > 2 else "")))
    quick = board.read(watch.STATE, None) or {}
    qage = (time.time() - quick["at"]) / 60 if quick.get("at") else None
    say("quick check (every 5 minutes): " + ("never ran - run: yardkeeper schedule --write" if qage is None
                                             else f"{qage:.0f} minutes ago" + ("  (not running: run yardkeeper schedule --write)" if qage > 30 else "")))
    say("sessions are asked automatically when disk or load is bad: " + ("on" if cfg.watch_ask else "off (watch_ask = true in config.toml turns it on)"))
    found = agents.detect()
    say("coding agents:" if found else "coding agents: none found")
    for a in found:
        state = {True: "connected", False: "not connected - run: yardkeeper setup", None: "cannot tell"}[agents.connected(a)]
        say(f"  {agents.LABELS[a]}: {state}")
    page = ui.running()
    say("see every session and send notes: yardkeeper ui" + (f"  (a page is open now on port {page[0]}; close it with yardkeeper ui --stop)" if page else ""))
    sdk = importlib.util.find_spec("anthropic") is not None
    key = any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))
    say(f"AI advice (optional): {'on' if cfg.ai_enabled else 'off'}; SDK {'installed' if sdk else 'not installed'}; "
        f"API key in environment: {'yes' if key else 'no'}")
    return 0 if ok else 1


def find(ids):
    snap = board.read(LAST, None)
    if not snap:
        raise SystemExit("No scan yet. Run `yardkeeper start` first (it only reads).")
    by_id = {i["id"]: i for i in snap["items"]}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise SystemExit(f"No item with id {', '.join(missing)} in the last scan. Ids change when things are removed or move; "
                         "run `yardkeeper scan` to see current ones.")
    return [by_id[i] for i in ids]


def main(argv=None):
    p = argparse.ArgumentParser(prog="yardkeeper", description="Keeps a shared developer machine healthy.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("init", help="write a starter config").add_argument("--root", action="append", required=True)
    s = sub.add_parser("scan", help="read-only report")
    s.add_argument("--json", action="store_true")
    s.add_argument("--no-sizes", action="store_true")
    s.add_argument("--no-fetch", action="store_true")
    s.add_argument("--all", action="store_true", help="list every kept item, not just the largest")
    st0 = sub.add_parser("start", help="first run with no setup: find repositories, show what it sees")
    st0.add_argument("--root", action="append", default=[], help="a folder of repositories (default: detected)")
    sub.add_parser("tick", help="hourly run: scan, analyse, notify, report")
    w = sub.add_parser("watch", help="quick look every 5 minutes: free disk, load and swap; asks sessions for help when they are bad")
    w.add_argument("--show", action="store_true", help="say what it would do, send nothing and record nothing")
    sub.add_parser("clean", help="orphaned build folders").add_argument("--apply", action="store_true")
    a = sub.add_parser("approve", help="remove items you have reviewed (needs a terminal)")
    a.add_argument("ids", nargs="+")
    for name in ("claim", "release"):
        c = sub.add_parser(name)
        c.add_argument("path")
        c.add_argument("--owner", required=True)
        if name == "claim":
            c.add_argument("--why", required=True)
            c.add_argument("--hours", type=float, default=24)
    sub.add_parser("claims")
    sub.add_parser("show", help="details of one item from the last run").add_argument("id")
    sub.add_parser("notices").add_argument("--session", required=True)
    u = sub.add_parser("ui", help="a small page: sessions at a glance, connect agents, send notes")
    u.add_argument("--port", type=int, default=0)
    u.add_argument("--no-open", action="store_true", help="print the link instead of opening a browser")
    u.add_argument("--stop", action="store_true", help="close the page that is open (it closes itself; nothing is signalled)")
    u.add_argument("--new", action="store_true", help="open a second page instead of reopening the first")
    u.add_argument("--idle-minutes", type=float, default=None, help="close after this long unused (default: ui_idle_minutes, 120)")
    rp = sub.add_parser("reply", help="answer a notice with one fixed word")
    rp.add_argument("item")
    rp.add_argument("answer", choices=board.ANSWERS)
    rp.add_argument("--session", required=True)
    sub.add_parser("mcp", help="MCP server on stdio (read-only plus claims; never deletes)")
    h = sub.add_parser("hook", help="agent hook: reads the hook's JSON on stdin")
    h.add_argument("--agent", choices=("claude", "cursor", "codex", "antigravity"), default="claude")
    st = sub.add_parser("setup", help="connect your coding agents (shows the changes and asks first)")
    st.add_argument("agent", nargs="?", choices=tuple(agents.LABELS), help="default: every agent found")
    st.add_argument("--yes", "--write", action="store_true", help="apply without asking")
    st.add_argument("--notices", action=argparse.BooleanOptionalAction, default=None,
                    help="reminder hooks for each session about its own finished work (default: ask; off with --yes)")
    st.add_argument("--remove", action="store_true", help="disconnect again")
    st.add_argument("--print", dest="preview", action="store_true", help="only show what would change")
    sub.add_parser("doctor", help="check the installation and agent connections")
    ad = sub.add_parser("advise", help="optional AI advice on the last scan (asks before sending)")
    ad.add_argument("--show", action="store_true", help="print exactly what would be sent; send nothing")
    ad.add_argument("--yes", action="store_true", help="send without asking")
    ad.add_argument("--no-names", action="store_true", help="leave out folder and session names")
    ad.add_argument("--limit", type=int, default=advise.MAX_ITEMS, help="how many of the largest items")
    sc = sub.add_parser("schedule", help="set up the hourly read-only report")
    sc.add_argument("--write", action="store_true", help="save the schedule files")
    sc.add_argument("--start", action="store_true", help="with --write: also start both jobs (macOS and Linux; Windows prints the command)")
    sc.add_argument("--remove", action="store_true", help="stop both jobs and delete the job files Yardkeeper wrote")
    sc.add_argument("--show", action="store_true", help="print the files instead of saving them")
    args = p.parse_args(argv)
    if args.cmd is None:
        print("Yardkeeper keeps a machine shared by coding agents healthy: it finds finished worktrees and build\n"
              "output, shows why everything else is kept, and removes nothing without your approval.\n\n"
              "Start here (reads only, takes a few minutes the first time):\n"
              "  yardkeeper start\n\n"
              "Then: yardkeeper setup (connect coding agents), yardkeeper ui (see every session, send notes),\n"
              "yardkeeper doctor (check), yardkeeper --help")
        return 0

    if args.cmd == "hook":
        return hook(args.agent)
    if args.cmd == "setup":
        return agents.run_setup(args.agent, args.yes, args.notices, args.remove, args.preview)
    if args.cmd == "doctor":
        return doctor()
    if args.cmd == "start":
        return start(args.root)
    if args.cmd == "mcp":
        from . import mcp
        return mcp.serve()
    if args.cmd == "init":
        os.makedirs(config.home_dir(), mode=0o700, exist_ok=True)
        path = os.path.join(config.home_dir(), "config.toml")
        if os.path.exists(path):
            raise SystemExit(f"{path} already exists")
        with open(path, "w") as fh:
            fh.write(config.SAMPLE.format(roots=", ".join(json.dumps(config.real(r)) for r in args.root)))
        print(path)
        return 0
    if args.cmd == "claim":
        board.claim(args.path, args.owner, args.why, args.hours)
        return 0
    if args.cmd == "release":
        return 0 if board.release(args.path, args.owner) else 1
    if args.cmd == "claims":
        print(json.dumps(board.claims(), indent=1))
        return 0
    if args.cmd == "ui":
        from . import ui
        config.load()  # a broken config stops here, with its message, before anything listens
        if args.stop:
            return ui.stop_running()
        return ui.serve(args.port, not args.no_open, idle_minutes=args.idle_minutes, reuse=not args.new)
    if args.cmd == "reply":
        board.answer(args.session, args.item, args.answer)
        print("noted")
        return 0
    if args.cmd == "notices":
        print("\n".join(board.take(args.session)))
        return 0

    if args.cmd == "show":
        it = find([args.id])[0]
        print(report.describe(it), end="")
        return 0

    cfg = config.load()
    if args.cmd == "advise":
        snap = board.read(LAST, None)
        if not snap:
            raise SystemExit("No scan yet. Run `yardkeeper start` first (it only reads).")
        try:
            return advise.run(cfg, snap, show=args.show, yes=args.yes, names=not args.no_names,
                              limit=args.limit, tty=sys.stdin.isatty())
        except advise.Unavailable as exc:
            raise SystemExit(str(exc))
    if args.cmd == "watch":
        cfg = config.load()
        result = watch.run(cfg, send=not args.show)
        if result is None:
            print("another quick look is still running")
            return 0
        print(watch.line(result, cfg))
        return 0
    if args.cmd == "schedule" and args.remove:
        for line in schedule.remove():
            print(line)
        print("Done. Your reports and settings in ~/.yardkeeper were kept.")
        return 0
    if args.cmd == "schedule":
        out, load_cmd = schedule.files()
        for path, body in out.items():
            if args.write:
                safe_write(path, body, replace=True, encoding="utf-16" if path.endswith(".xml") else None)
                print("wrote", path)
            elif args.show:
                print(f"# {path}\n{body}")
        if args.write:
            if not args.start:
                print("\nThat only saves the schedules. To start them (the full report every hour and a quick disk and load check every 5 minutes; they delete nothing):\n  " + load_cmd + "\nOr do both steps at once next time: yardkeeper schedule --write --start")
            if load_cmd.startswith("systemctl"):
                print("On a server, also run  loginctl enable-linger  or it stops when you log out.")
            if args.start and sys.platform != "win32":
                for cmd in load_cmd.split("\n  "):
                    r = system.run(shlex.split(cmd), timeout=60)
                    print(("started: " if r.rc == 0 else "could not start (already running?): ") + cmd)
        else:
            print("This sets up two background jobs: a full report every hour and a quick disk and load check every 5 minutes; neither deletes anything.\n"
                  "  1. yardkeeper schedule --write      saves the schedule files\n"
                  f"  2. {load_cmd}\n"
                  "     (printed again after step 1)\n"
                  "To read the files before saving them: yardkeeper schedule --show")
        return 0
    if args.cmd == "clean":  # needs no repository scan
        if args.apply:
            try:
                approval.prove_person()
            except approval.NotAPerson as exc:
                raise SystemExit(str(exc))
        offered = [i for i in derived_data_items(cfg, Usage.collect(), board.claims()) if i["tier"] == 1]
        if not offered:
            print("Nothing to remove: no orphaned build folders found.")
        for it in offered:
            if not args.apply:
                print("would remove", board.clean(it["path"]))
                continue
            try:
                actions.execute(cfg, it)
                print("removed", board.clean(it["path"]))
            except (actions.Refused, OSError) as exc:
                print("kept", board.clean(it["path"]), "-", board.clean(exc))
        if offered and not args.apply:
            print("\nNothing was removed. To remove these: yardkeeper clean --apply   (asks for your account password)")
        return 0
    if not cfg.roots and args.cmd in ("scan", "tick"):  # approve and the rest work from the last scan
        cfg.roots = config.detect_roots()  # nothing saved: look in the usual places, this run only
        if not cfg.roots:
            raise SystemExit("I could not find your repositories. Run: yardkeeper start --root ~/path/to/repos")
        print("(no settings yet; looking in " + ", ".join(cfg.roots) + ". Run `yardkeeper start` to save them.)",
              file=sys.stderr)
    if args.cmd == "scan":
        if args.no_fetch:
            cfg.fetch = False
        snap = scan(cfg, sizes=not args.no_sizes)
        board.write(LAST, snap)  # the ids it prints must work with `show` and `approve` afterwards
        print(json.dumps(snap, indent=1) if args.json else report.render(snap, full=args.all), end="")
    elif args.cmd == "tick":
        print(tick(cfg), end="")
    elif args.cmd == "approve":
        try:
            approval.prove_person()
        except approval.NotAPerson as exc:
            raise SystemExit(str(exc))
        failed = 0
        for it in find(args.ids):
            if input(f"Remove {it['kind']} {board.clean(it['path'])}? Type its id to confirm: ").strip() != it["id"]:
                print("skipped")
                continue
            try:
                actions.execute(cfg, it, approved=True)
                print("removed")
            except (actions.Refused, OSError) as exc:
                print("kept -", board.clean(exc))
                failed = 1
        return failed
    return 0
