# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""One read-only pass over the machine."""
import glob
import os
import re
import tempfile
import time

from . import board, gitinfo, policy, sessions as agents
from .config import real
from .system import Usage, dir_size, free_bytes, is_link, load_per_core, processes, total_bytes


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


def scan(cfg, sizes=True, usage=None):
    usage = usage or Usage.collect()
    claims = board.claims()
    procs = processes()
    live = agents.all_sessions(cfg, procs)
    items, notes, gone = [], [], []
    if usage.paths is None:
        notes.append("process usage unavailable (is lsof installed?): everything is kept")
    for repo in gitinfo.discover_repos(cfg.roots):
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
        for t in trees[1:]:  # the first entry is the main checkout and is never an item
            e = gitinfo.inspect(repo, t, base, paths, cfg.regenerable)
            it = policy.worktree_item(cfg, e, usage, claims, live)
            items.append(it)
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
    busy = load_per_core() > cfg.max_load_per_core
    if busy:
        notes.append("machine is busy: sizes not measured this time")
    cache = board.read("sizes.json", {})
    for it in items:
        s, how = agents.owner_of(it["path"], live, it.get("lock_reason", ""))
        it["owner"], it["owner_id"], it["owner_evidence"] = (s["name"], s["id"], how) if s else ("", "", "")
        if not sizes or not os.path.isdir(it["path"]):
            continue
        old = cache.get(it["path"])
        ttl = (cfg.scratch_size_cache_hours if it["kind"] == "agent-scratch" else cfg.size_cache_hours) * 3600
        if old and time.time() - old[1] < ttl:
            it["bytes"] = old[0]
        elif not busy:
            it["bytes"] = dir_size(it["path"])
            if it["bytes"] is not None:
                cache[it["path"]] = [it["bytes"], time.time()]
    if sizes:
        board.write("sizes.json", {p: v for p, v in cache.items() if os.path.isdir(p)})
    small = cfg.min_output_mb * 1024 * 1024
    items = [i for i in items if i["kind"] != "build-output" or i["bytes"] is None or i["bytes"] >= small]
    probe = real(cfg.roots[0]) if cfg.roots else os.path.expanduser("~")
    return {"ts": time.time(), "free": free_bytes(probe), "total": total_bytes(probe),
            "load_per_core": load_per_core(), "sessions": live, "items": items, "notes": notes,
            "processes": process_findings(procs, gone)}
