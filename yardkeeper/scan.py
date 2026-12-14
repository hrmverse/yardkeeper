# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""One read-only pass over the machine."""
import glob
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from . import board, busy as busy_mod, gitinfo, policy, sessions as agents
from .config import real
from .system import (Usage, dir_size, free_bytes, is_link, load_per_core, memory_free_percent, processes,
                     swap_used_percent, total_bytes)


SESSION_DIR = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def scratch_folders():
    uid = os.getuid() if hasattr(os, "getuid") else None
    bases = ([f"/private/tmp/claude-{uid}", f"/tmp/claude-{uid}"] if uid is not None
             else glob.glob(os.path.join(tempfile.gettempdir(), "claude*")))
    for base in bases:
        if os.path.isdir(base):
            return sorted({real(p) for p in glob.glob(os.path.join(base, "*", "*"))
                           if os.path.isdir(p) and SESSION_DIR.fullmatch(os.path.basename(p))})
    return []


def temp_roots(cfg):
    names = cfg.temp_roots or ["/tmp", tempfile.gettempdir()]
    out = []
    for n in names:
        r = real(n)
        if os.path.isdir(r) and r not in out:
            out.append(r)
    return out


def temp_report(cfg, cache, measure, scratch_bytes):
    """Report only: the biggest entries in the temp folders, so a person can see where space
    went. Nothing here is ever offered for removal; entries are other programs' files.
    Links and entries owned by someone else are skipped, and the session scratch folders are
    counted once, in their own line."""
    me = os.getuid() if hasattr(os, "getuid") else None
    rows, skipped = [], False
    for root in temp_roots(cfg):
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for e in entries[:2000]:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if e.is_symlink() or (me is not None and st.st_uid != me) or not (e.is_dir(follow_symlinks=False) or e.is_file(follow_symlinks=False)):
                continue
            if e.is_dir(follow_symlinks=False) and (e.name == f"claude-{me}" if me is not None else e.name.startswith("claude")):
                continue
            if e.is_dir(follow_symlinks=False):
                old = cache.get(e.path)
                if old and time.time() - old[1] < cfg.size_cache_hours * 3600:
                    n = old[0]
                elif measure:
                    n = dir_size(e.path, timeout=20)
                    if n is not None:
                        cache[e.path] = [n, time.time()]
                else:
                    n = None
                if n is None:
                    skipped = True
                    continue
            else:
                n = st.st_size
            rows.append({"path": real(e.path), "bytes": n, "age_days": round(max(0, time.time() - st.st_mtime) / 86400, 1)})
    rows.sort(key=lambda r: -r["bytes"])
    return {"roots": temp_roots(cfg), "scratch_bytes": scratch_bytes, "other_bytes": sum(r["bytes"] for r in rows),
            "top": rows[:8], "skipped": skipped}


def simulator_devices():
    """How many simulator device folders exist (information only; never touched). None if there is no such folder."""
    try:
        return sum(1 for e in os.scandir(real("~/Library/Developer/CoreSimulator/Devices")) if e.is_dir(follow_symlinks=False))
    except OSError:
        return None


def protected_state(cfg):
    """How many entries each existing protected folder holds (information only; never touched).
    -1 for a protected file. A path that does not exist is left out."""
    out = {}
    for p in cfg.protected_paths():
        try:
            out[p] = sum(1 for _ in os.scandir(p)) if os.path.isdir(p) else (-1 if os.path.exists(p) else None)
        except OSError:
            out[p] = None
    return {k: v for k, v in out.items() if v is not None}


def derived_data_items(cfg, usage, claims):
    dd = real(cfg.derived_data)
    return [policy.derived_data_item(cfg, p, usage, claims)
            for p in sorted(glob.glob(os.path.join(dd, "*-*")))
            if os.path.isdir(p) and not is_link(p)]


def process_findings(procs, gone_roots):
    """Report only. Yardkeeper never signals a process."""
    out = []
    for p in procs or []:
        if p["cpu"] >= 90 and ("-" in p["etime"]):
            out.append(dict(p, finding="busy for more than a day"))
        elif any(g + "/" in p["command"] for g in gone_roots):
            out.append(dict(p, finding="runs from a folder that no longer exists"))
    return out


def workers(cfg, load):
    """How many git and size commands may run at once: a few on a roomy machine, one on a loaded
    or small one. The scan must never be what makes the machine slow."""
    if load > cfg.max_load_per_core:
        return 1
    return max(1, min(4, (os.cpu_count() or 1) // 4))


def scan(cfg, sizes=True, usage=None, progress=None, ignore_busy=False):
    say = progress or (lambda msg: None)
    say("Looking at running programs and open files...")
    usage = usage or Usage.collect()
    claims = board.claims()
    procs = processes()
    live = agents.all_sessions(cfg, procs)
    items, notes, gone = [], [], []
    if usage.paths is None:
        notes.append("process usage unavailable (is lsof installed?): everything is kept")
    repos = list(gitinfo.discover_repos(cfg.roots))
    say(f"Checking {len(repos)} repositories and their worktrees...")
    todo_trees = []
    for repo in repos:
        if gitinfo.runs_programs(repo) is not False:
            notes.append(f"skipped {repo}: its git config would run other programs")
            continue
        if cfg.fetch and gitinfo.fetch(repo) is False:
            notes.append(f"fetch failed for {repo}: merge states may be out of date")
        trees = gitinfo.list_worktrees(repo)
        if trees is None:
            notes.append(f"could not list worktrees of {repo}")
            continue
        base = gitinfo.base_ref(repo)
        paths = [t["path"] for t in trees]
        # the first entry is the main checkout and is never an item
        todo_trees += [(repo, t, base, paths) for t in trees[1:]]
    pool = workers(cfg, load_per_core())
    with ThreadPoolExecutor(max_workers=pool) as together:  # map keeps the order given
        inspected = list(together.map(lambda x: gitinfo.inspect(*x, cfg.regenerable), todo_trees))
    for (repo, t, _, _), e in zip(todo_trees, inspected):
        items.append(policy.worktree_item(cfg, e, usage, claims, live))
        if e["stale"]:
            gone.append(t["path"])
        elif e["ignored"]:
            for rel in e["ignored"]["regenerable"]:
                if os.path.basename(rel) in gitinfo.BULKY and os.path.isdir(os.path.join(t["path"], rel)):
                    items.append(policy.build_output_item(cfg, repo, t["path"], rel, usage, claims,
                                                          t["locked"], live))
    items += derived_data_items(cfg, usage, claims)
    for p in scratch_folders():
        items.append(policy.item("agent-scratch", p, 0, ["scratch space: only its session knows what matters"]))
    for f in busy_mod.idle_servers(procs, live):
        it = policy.item("idle-process", f"pid {f['pid']}", 0, ["a long-idle program: only a person or its session may stop it"])
        it.update(f, bytes=f["rss_kb"] * 1024, owner_evidence="runs under its session" if f["owner"] else "")
        items.append(it)
    for d in busy_mod.duplicate_jobs(procs, live):
        it = policy.item("duplicate-jobs", d["kind"], 0, ["advice only: Yardkeeper never stops a job"])
        it.update(id=d["id"], program=d["kind"], owners=d["owners"], owner="", owner_id="", owner_evidence="")
        items.append(it)
    busy = load_per_core() > cfg.max_load_per_core and not ignore_busy
    if busy:
        notes.append("machine is busy: sizes not measured this time")
    todo = sum(1 for i in items if i["kind"] not in ("idle-process", "duplicate-jobs"))
    say(f"Measuring sizes of {todo} folders (the slow part; later runs reuse these)...")
    cache = board.read("sizes.json", {})
    unmeasured = []
    for it in items:
        if it["kind"] in ("idle-process", "duplicate-jobs"):
            continue
        s, how = agents.owner_of(it["path"], live, it.get("lock_reason", ""))
        it["owner"], it["owner_id"], it["owner_evidence"] = (s["name"], s["id"], how) if s else ("", "", "")
        if not sizes or not os.path.isdir(it["path"]):
            continue
        old = cache.get(it["path"])
        ttl = (cfg.scratch_size_cache_hours if it["kind"] == "agent-scratch" else cfg.size_cache_hours) * 3600
        if old and time.time() - old[1] < ttl:
            it["bytes"] = old[0]
        elif not busy:
            unmeasured.append(it)
    with ThreadPoolExecutor(max_workers=pool) as together:
        for n, (it, size) in enumerate(zip(unmeasured, together.map(lambda i: dir_size(i["path"]), unmeasured)), 1):
            it["bytes"] = size
            if size is not None:
                cache[it["path"]] = [size, time.time()]
            if n % 15 == 0:
                say(f"  ...{n} of {len(unmeasured)} measured")
    temp = None
    if cfg.temp_report and sizes:
        temp = temp_report(cfg, cache, not busy, sum(i["bytes"] or 0 for i in items if i["kind"] == "agent-scratch"))
    if sizes:
        board.write("sizes.json", {p: v for p, v in cache.items() if os.path.isdir(p)})
    small = cfg.min_output_mb * 1024 * 1024
    items = [i for i in items if i["kind"] != "build-output" or i["bytes"] is None or i["bytes"] >= small]
    probe = real(cfg.roots[0]) if cfg.roots else os.path.expanduser("~")
    rows = busy_mod.attribute(procs, live)
    return {"ts": time.time(), "free": free_bytes(probe), "total": total_bytes(probe),
            "load_per_core": load_per_core(), "sessions": live, "items": items, "notes": notes, "temp": temp,
            "memory_note": busy_mod.memory_note(memory_free_percent(), rows),
            "swap_percent": swap_used_percent(),
            "by_session": [{"id": r["id"], "name": r["label"], "rss_kb": r["rss_kb"], "cpu": round(r["cpu"])}
                           for r in rows if r["kind"] == "session" and r["id"]],
            "simulators": busy_mod.simulators(procs),
            "simulator_devices": simulator_devices(),
            "protected_state": protected_state(cfg),
            "why_busy": busy_mod.why_busy(rows, load_per_core(), os.cpu_count() or 1)
            if load_per_core() > cfg.max_load_per_core else "",
            "processes": process_findings(procs, gone)}
