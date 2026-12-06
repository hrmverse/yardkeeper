# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The only place that decides what may be deleted. Deterministic, and every
unknown counts against deletion. No model output reaches this module.

Tiers: 1 = provably orphaned and rebuildable (may run unattended if opted in)
       2 = safe on the evidence, but a person must approve
       0 = report only
"""
import hashlib
import os
import plistlib
import re
import time

from .config import real
from .gitinfo import git, holds_keepsake
from .system import inside, is_gone, is_link, modified_since, overlaps


def item_id(kind, path):
    return hashlib.sha256(f"{kind}\0{path}".encode("utf-8", "surrogateescape")).hexdigest()[:8]


def common_blockers(cfg, path, usage, claims, idle_hours):
    why = []
    for p in cfg.protected_paths():
        if overlaps(path, p):
            why.append("protected path")
            break
    for c in claims:
        if overlaps(path, c["path"]):
            why.append("claimed by a session (see `yardkeeper claims`)")
    used = usage.in_use(path)
    if used is None:
        why.append("cannot tell whether a process is using it")
    elif used:
        why.append("a running process is using it")
    if not why:  # the file walk is the slow check, so it runs last
        changed = modified_since(path, time.time() - idle_hours * 3600)
        if changed is None:
            why.append("could not check for recent changes")
        elif changed:
            why.append(f"changed in the last {idle_hours:g} h")
    return why


def item(kind, path, tier, blockers, **extra):
    return dict(extra, id=item_id(kind, path), kind=kind, path=path,
                tier=0 if blockers else tier, blockers=blockers, bytes=None)


def worktree_item(cfg, e, usage, claims, sessions):
    why = []
    path = e["path"]
    if e["stale"]:
        why.append("record without a readable checkout (never pruned automatically)")
    else:
        if e["locked"]:
            why.append("locked")
        if e["dirty"] is None:
            why.append("status unreadable")
        elif e["dirty"]:
            why.append(f"{e['dirty']} uncommitted or untracked files")
        if e.get("unsafe_config"):
            why.append("its git config would run other programs")
        if e["merged"] == "no":
            why.append("work not merged")
        elif e["merged"] == "empty":
            why.append("no commits yet: not finished work")
        elif e["merged"] == "unknown":
            why.append("merge state unknown")
        if e["stranded"] is None:
            why.append("cannot tell whether its commits are on a branch")
        elif e["stranded"]:
            why.append(f"{e['stranded']} commits in its history that no branch or tag points to")
        if e["hidden"] is None:
            why.append("cannot check for hidden edits")
        elif e["hidden"]:
            why.append(f"{e['hidden']} tracked files are hidden from git status")
        if e["ignored"] is None:
            why.append("ignored files unreadable")
        elif e["ignored"]["precious"]:
            why.append(f"{len(e['ignored']['precious'])} ignored files that cannot be rebuilt")
        if e["submodules"]:
            why.append("has submodules")
        if e["nested"]:
            why.append("contains another worktree")
        if any(s["cwd"] and inside(s["cwd"], path) for s in sessions):
            why.append("an agent session is working in it")
        why += common_blockers(cfg, path, usage, claims, cfg.idle_hours)
    return item("worktree", path, 2, why, repo=e["repo"], branch=e["branch"], head=e["head"],
                merged=e["merged"], lock_reason=e["lock_reason"])


def build_output_item(cfg, repo, wt, rel, usage, claims, locked, sessions=()):
    path = os.path.join(wt, rel)
    why = []
    if locked:  # a lock protects everything inside, rebuildable or not
        why.append("its worktree is locked")
    if is_link(path) or real(path) != path or not os.path.isdir(path):
        why.append("not a plain folder")
    elif git(wt, "check-ignore", "-q", "--", rel).rc != 0:
        why.append("not ignored by git")
    else:
        tracked = git(wt, "ls-files", "-z", "--", rel)
        if tracked.rc != 0 or tracked.out:
            why.append("contains tracked files")
        elif holds_keepsake(path) is not False:
            why.append("may hold something a rebuild would not restore")
    # a program started anywhere in the worktree may be loading from this folder
    if usage.in_use(wt) is not False:
        why.append("its worktree is in use, or that cannot be established")
    if any(s["cwd"] and inside(s["cwd"], wt) for s in sessions):
        why.append("an agent session is working in its worktree")
    why += common_blockers(cfg, path, usage, claims, cfg.idle_hours)
    return item("build-output", path, 2, why, repo=repo, worktree=wt, rel=rel)


XCODE_NAME = re.compile(r"[A-Za-z0-9_.+ -]+-[a-z]{28}")


def derived_data_item(cfg, path, usage, claims):
    """Xcode build folder; orphaned when the project it was built from is gone."""
    try:
        with open(os.path.join(path, "info.plist"), "rb") as fh:
            project = plistlib.load(fh)["WorkspacePath"]
        if not isinstance(project, str) or not os.path.isabs(project):
            raise ValueError("no absolute project path")
        gone = is_gone(project)
        if gone:  # the volume that held the project must be present, not merely unmounted
            top = os.path.dirname(project)
            while os.path.dirname(top) != top and not os.path.lexists(top):
                top = os.path.dirname(top)
            if os.stat(top).st_dev != os.stat(os.path.dirname(path)).st_dev:
                gone = None
    except Exception:  # unreadable or malformed: unknown
        project, gone = "", None
    if not XCODE_NAME.fullmatch(os.path.basename(path)) or os.path.basename(os.path.dirname(path)) != "DerivedData":
        why = ["not an Xcode build folder"]
    elif gone is None:
        why = ["cannot establish which project it belongs to"]
    elif not gone:
        why = ["its project still exists"]
    else:
        why = common_blockers(cfg, path, usage, claims, cfg.orphan_idle_hours)
    return item("orphan-build", path, 1, why, project=project)
