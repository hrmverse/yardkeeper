# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Deletion. Evidence is gathered again immediately before acting."""
import json
import os
import shutil
import stat
import sys
import time

from . import board, gitinfo, policy, sessions as agents
from .config import home_dir, real
from .system import WINDOWS, Usage, free_bytes, is_link, overlaps, processes, run


class Refused(Exception):
    pass


def audit(entry):
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    with open(os.path.join(home_dir(), "audit.jsonl"), "a") as fh:
        fh.write(json.dumps(dict(entry, ts=time.time())) + "\n")


def reverify(cfg, old, usage):
    claims = board.claims(strict=True)
    path = old["path"]
    if old["kind"] != "orphan-build" and gitinfo.runs_programs(old["repo"]) is not False:
        raise Refused("its repository's git config would run other programs")
    if old["kind"] == "orphan-build":
        return policy.derived_data_item(cfg, path, usage, claims)
    if old["kind"] == "build-output":
        trees = gitinfo.list_worktrees(old["repo"])
        match = [t for t in trees or [] if t["path"] == old["worktree"]]
        if not match:
            raise Refused("cannot confirm the state of its worktree")
        return policy.build_output_item(cfg, old["repo"], old["worktree"], old["rel"], usage, claims,
                                        match[0]["locked"],
                                        agents.all_sessions(cfg, processes()))
    if old["kind"] == "worktree":
        trees = gitinfo.list_worktrees(old["repo"]) or []
        match = [t for t in trees[1:] if t["path"] == path]
        if not match:
            raise Refused("no longer a worktree of this repository")
        e = gitinfo.inspect(old["repo"], match[0], gitinfo.base_ref(old["repo"]), [t["path"] for t in trees],
                            cfg.regenerable)
        live = agents.all_sessions(cfg, processes())
        return policy.worktree_item(cfg, e, usage, claims, live)
    raise Refused(f"{old['kind']} items are report only")


def delete_folder(path, parent):
    if is_link(path) or real(path) != path or os.path.dirname(path) != parent or path == parent:
        raise Refused("path failed the containment check")
    device = os.lstat(path).st_dev
    if os.path.ismount(path) or os.lstat(parent).st_dev != device:
        raise Refused("it is a mount point")

    def fail(exc):
        raise Refused(f"cannot read all of it: {exc}")

    for d, dirs, _ in os.walk(path, onerror=fail):
        for n in dirs:
            if os.lstat(os.path.join(d, n)).st_dev != device:
                raise Refused("another filesystem is mounted inside it")
    def unlock(func, p, exc):
        # Windows refuses to delete read-only files: clear the flag once and retry
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            raise exc if isinstance(exc, BaseException) else exc[1]

    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=unlock if WINDOWS else None)
        else:
            shutil.rmtree(path, onerror=(lambda f, p, ei: unlock(f, p, ei[1])) if WINDOWS else None)
    except OSError as exc:
        raise Refused(f"PARTIALLY removed, check it: {exc}")


def last_look(old, new, collect):
    """Claims and processes may have changed during the slow checks."""
    usage = collect()
    paths = [new["path"]] + ([new["worktree"]] if new["kind"] == "build-output" else [])
    for path in paths:
        if any(overlaps(path, c["path"]) for c in board.claims(strict=True)):
            raise Refused("claimed while it was being checked")
        if usage.in_use(path) is not False:
            raise Refused("came into use while it was being checked")


def execute(cfg, old, approved=False, collect=None):
    collect = collect or Usage.collect
    new = reverify(cfg, old, collect())
    if new["blockers"]:
        raise Refused("; ".join(new["blockers"]))
    if new["tier"] != 1 and not approved:
        raise Refused("needs a person's approval")
    path = new["path"]
    parent = os.path.dirname(path)
    with board.locked("claims"):  # no claim can be added between the last look and the removal
        last_look(old, new, collect)
        before = free_bytes(parent)
        entry = {"kind": new["kind"], "path": path, "approved": approved,
                 "branch": new.get("branch"), "head": new.get("head")}
        audit(dict(entry, action="removing"))
        try:
            if new["kind"] == "orphan-build":
                delete_folder(path, real(cfg.derived_data))
            elif new["kind"] == "build-output":
                delete_folder(path, parent)
            else:
                remove_worktree(cfg, new)
        except (Refused, OSError) as exc:
            audit(dict(entry, action="failed", error=str(exc)[:300]))
            raise
        audit(dict(entry, action="removed", freed=free_bytes(parent) - before))
    return new


def remove_worktree(cfg, new):
    path = new["path"]
    template = cfg.remove_commands.get(new["repo"])
    if template:
        if any(c in path for c in "$`\n"):  # tools such as make expand these
            raise Refused("path has characters that a custom command might execute")
        try:
            argv = [a.format(repo=new["repo"], path=path) for a in template]
        except (IndexError, KeyError, ValueError) as exc:
            raise Refused(f"bad remove_commands template: {exc}")
    else:  # never --force: git's own refusals are a second line of defence
        argv = gitinfo.GIT + ["-C", new["repo"], "worktree", "remove", path]
    r = run(argv, timeout=600)
    if r.rc != 0 or os.path.exists(path):
        raise Refused(f"removal command failed: {r.err.strip()[:300]}")
