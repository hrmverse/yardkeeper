# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Evidence about git repositories and worktrees."""
import os
import time

from .config import real
from .system import is_gone, is_link, run, within

# Never let inspecting a repository run its hooks or monitors, take optional locks,
# or trigger automatic maintenance (which can prune worktree records).
GIT = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
       "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "protocol.ext.allow=never",
       "--no-optional-locks"]

# Repository-level settings that make ordinary git commands run other programs.
EXECUTES = (r"^(filter\..*\.(clean|smudge|process)|merge\..*\.driver|core\.(sshcommand|gitproxy)|"
            r"credential\..*helper|remote\..*\.(uploadpack|receivepack)|"
            r"diff\..*\.(textconv|command)|diff\.external|core\.(askpass|editor|pager))$")

REGENERABLE = {"node_modules", "target", "build", "dist", ".dart_tool", ".venv", "venv",
               "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".next",
               ".turbo", ".gradle", "Pods", "DerivedData", ".DS_Store"}
# rebuildable folders that are usually large enough to remove on their own
BULKY = {"node_modules", "target", "build", "dist", ".dart_tool", ".venv", "venv", ".next",
         ".gradle", "Pods", "DerivedData"}
# Found anywhere inside a "rebuildable" folder, these mean it is not just rebuildable.
KEEPSAKES = (".ipa", ".apk", ".aab", ".xcarchive", ".dmg", ".pkg", ".msi", ".dsym",
             ".jks", ".keystore", ".p12", ".pfx", ".mobileprovision")
# Package managers legitimately install certificates and sample databases, so these
# only count inside build output, not inside dependency folders.
OUTPUT_KEEPSAKES = (".pem", ".key", ".sqlite", ".sqlite3", ".db")
DEPENDENCIES = {"node_modules", ".venv", "venv", "Pods", ".dart_tool"}


def git(repo, *args, timeout=60):
    return run(GIT + ["-C", repo, *args], timeout=timeout)


def discover_repos(roots, depth=2):
    repos = []

    def walk(d, left):
        if os.path.isdir(os.path.join(d, ".git")):
            repos.append(d)
            return
        if left == 0:
            return
        try:
            with os.scandir(d) as it:
                subs = [e.path for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
        except OSError:
            return
        for s in subs:
            walk(s, left - 1)

    for r in roots:
        walk(real(r), depth)
    return sorted(set(repos))


def list_worktrees(repo):
    # -z: a newline inside a path cannot forge another worktree record
    r = git(repo, "worktree", "list", "--porcelain", "-z")
    if r.rc != 0:
        return None
    out, blocks, cur = [], [], []
    for field in r.out.split("\0"):
        if field:
            cur.append(field)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    for block in blocks:
        w = {"locked": False, "lock_reason": "", "prunable": False, "branch": "", "head": ""}
        for line in block:
            key, _, val = line.partition(" ")
            if key == "worktree":
                w["path"] = real(val)
            elif key == "HEAD":
                w["head"] = val
            elif key == "branch":
                w["branch"] = val.removeprefix("refs/heads/")
            elif key == "locked":
                w["locked"], w["lock_reason"] = True, val
            elif key == "prunable":
                w["prunable"] = True
        if "path" in w:
            out.append(w)
    return out


def base_ref(repo):
    r = git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    candidates = ([r.out.strip()] if r.rc == 0 else []) + [
        "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master"]
    for c in candidates:
        if git(repo, "rev-parse", "-q", "--verify", c + "^{commit}").rc == 0:
            return c
    return None


def runs_programs(repo):
    """True if the repository's own config would make inspection execute something;
    None if that cannot be established."""
    r = git(repo, "config", "--show-scope", "--name-only", "--get-regexp", EXECUTES)
    if r.rc == 1:
        return False
    if r.rc != 0:
        return None
    return any(line.split()[0] in ("local", "worktree") for line in r.out.splitlines() if line.strip())


def fetch(repo):
    if git(repo, "remote", "get-url", "origin").rc != 0:
        return None
    return git(repo, "fetch", "-q", "--no-auto-gc", "--no-recurse-submodules", "origin", timeout=90).rc == 0


def never_committed(wt):
    """True when the branch's own reflog holds nothing but its creation. A missing or
    expired reflog says nothing, so that counts as not-empty (old work)."""
    br = git(wt, "symbolic-ref", "-q", "HEAD")
    if br.rc != 0:
        return False
    log = git(wt, "reflog", "show", "--format=%gs", br.out.strip(), "--")
    lines = [x for x in log.out.splitlines() if x.strip()]
    return log.rc == 0 and bool(lines) and all(x.startswith("branch: Created") for x in lines)


def merge_state(wt, base):
    """'ancestor' | 'content' (squash-merged) | 'empty' (no commits yet) | 'no' | 'unknown'"""
    if not base:
        return "unknown"
    r = git(wt, "merge-base", "--is-ancestor", "HEAD", base)
    if r.rc == 0:
        head, tip = git(wt, "rev-parse", "HEAD"), git(wt, "rev-parse", base + "^{commit}")
        if head.rc != 0 or tip.rc != 0:
            return "unknown"
        if head.out.strip() == tip.out.strip() and never_committed(wt):
            return "empty"  # a branch nobody has committed to yet is not finished work
        return "ancestor"
    if r.rc != 1:
        return "unknown"
    merged = git(wt, "merge-tree", "--write-tree", base, "HEAD")
    tree = git(wt, "rev-parse", base + "^{tree}")
    if merged.rc == 0 and tree.rc == 0 and merged.out.split()[:1] == tree.out.split():
        return "content"
    return "no" if merged.rc in (0, 1) else "unknown"


def holds_keepsake(path, budget=20):
    """Does this folder contain something a rebuild would not bring back? None if unsure."""
    deadline = time.monotonic() + budget
    suffixes = KEEPSAKES
    if os.path.basename(path) not in DEPENDENCIES:
        suffixes += OUTPUT_KEEPSAKES
    output = os.path.basename(path) not in DEPENDENCIES

    def fail(exc):
        raise exc

    try:
        for _, dirs, files in os.walk(path, onerror=fail):
            if ".git" in dirs or ".git" in files:
                return True  # a nested repository may hold the only copy of its commits
            for n in dirs + files:
                low = n.lower()
                if low.endswith(suffixes) or (output and (low == ".env" or low.startswith(".env."))):
                    return True
            if time.monotonic() > deadline:
                return None
    except OSError:
        return None
    return False


def stranded_commits(wt, base):
    """Commits reachable from this worktree's HEAD or its history, but from no local
    branch, tag or the base branch. Removing the worktree would orphan them."""
    log = git(wt, "log", "-g", "--format=%H", "HEAD", "--")
    head = git(wt, "rev-parse", "HEAD")
    if log.rc != 0 or head.rc != 0:
        return None
    shas = list(dict.fromkeys(head.out.split() + log.out.split()))
    total = 0
    for i in range(0, len(shas), 500):
        r = git(wt, "rev-list", "--count", *shas[i:i + 500], "--not", "--branches", "--tags",
                *([base] if base else []), "--")
        if r.rc != 0:
            return None
        total += int(r.out)
    return total


def hidden_files(wt):
    """Tracked files whose edits `git status` has been told to ignore."""
    r = git(wt, "ls-files", "-v", "-z")
    if r.rc != 0:
        return None
    hidden = 0
    for x in r.out.split("\0"):
        # "S" with no file on disk is an ordinary sparse checkout: nothing there to lose
        if x and (x[0].islower() or (x[0] == "S" and os.path.lexists(os.path.join(wt, x[2:])))):
            hidden += 1
    return hidden


def ignored_entries(wt, extra=()):
    """Ignored files split into rebuildable folders and everything else.
    "Everything else" would be silently destroyed by removing the worktree."""
    r = git(wt, "status", "--porcelain", "-z", "--ignored", "--untracked-files=normal", timeout=120)
    if r.rc != 0:
        return None
    regenerable, precious = [], []
    for entry in r.out.split("\0"):
        if not entry.startswith("!! "):
            continue
        rel = entry[3:].rstrip("/")
        full = os.path.join(wt, rel)
        if is_link(full):
            continue  # removing a link loses nothing
        name = os.path.basename(rel)
        if name in REGENERABLE or name in extra or name.endswith(".pyc"):
            if os.path.isdir(full) and holds_keepsake(full) is not False:
                precious.append(rel)
            else:
                regenerable.append(rel)
        else:
            precious.append(rel)
    return {"regenerable": regenerable, "precious": precious}


def inspect(repo, wt, base, all_paths, extra=()):
    path = wt["path"]
    e = dict(wt, repo=repo, base=base, stale=False, dirty=None, merged="unknown",
             stranded=None, hidden=None, ignored=None, submodules=False, nested=False,
             unsafe_config=False)
    gone = is_gone(os.path.join(path, ".git"))
    if wt["prunable"] or gone is not False:
        e["stale"] = True
        return e
    if runs_programs(path) is not False:  # a per-worktree config can add filters the main one lacks
        e["unsafe_config"] = True
        return e
    status = git(path, "status", "--porcelain", "-z", "--untracked-files=all", timeout=120)
    if status.rc == 0:
        e["dirty"] = len([x for x in status.out.split("\0") if x])
    e["merged"] = merge_state(path, base)
    e["stranded"] = stranded_commits(path, base)
    e["hidden"] = hidden_files(path)
    e["ignored"] = ignored_entries(path, extra)
    e["submodules"] = os.path.exists(os.path.join(path, ".gitmodules"))
    e["nested"] = any(p != path and within(p, path) for p in all_paths)
    return e
