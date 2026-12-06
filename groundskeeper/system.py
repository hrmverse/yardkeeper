# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Facts about the machine. Anything that cannot be established returns None,
and None is never treated as "safe"."""
import bisect
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass


@dataclass
class Result:
    rc: int
    out: str
    err: str


UTF8 = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"


def run(args, timeout=30, cwd=None):
    # an inherited GIT_DIR, GIT_CONFIG_* or GIT_EXTERNAL_DIFF would aim git at another repository
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", LC_ALL=UTF8)
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
                           timeout=timeout, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return Result(124, "", "timeout")
    except OSError as exc:
        return Result(127, "", str(exc))
    return Result(p.returncode, p.stdout, p.stderr)


def within(path, parent):
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def key(path):
    """Comparison form for protection checks. macOS volumes usually ignore case and
    Unicode normalisation, so compare that way everywhere: over-protecting is safe."""
    return unicodedata.normalize("NFC", path).casefold()


def overlaps(a, b):
    a, b = key(a), key(b)
    return within(a, b) or within(b, a)


def inside(path, parent):
    return within(key(path), key(parent))


def unescape(text):
    """lsof prints bytes it dislikes as \\xNN."""
    return re.sub(r"(?:\\x[0-9a-fA-F]{2})+",
                  lambda m: bytes.fromhex(m.group(0).replace("\\x", "")).decode("utf-8", "surrogateescape"),
                  text)


def is_gone(path):
    """True only on a definite "does not exist"; None if we cannot tell."""
    if not os.path.isabs(path):
        return None
    parts = path.split("/")
    if len(parts) > 2 and parts[1] == "Volumes" and not os.path.ismount("/".join(parts[:3])):
        return None  # unplugged drive
    if len(parts) > 1 and parts[1] in ("mnt", "media", "net", "run") and not os.path.exists(path):
        return None  # may be a share that is not mounted right now
    try:
        os.stat(path)
        return False
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return None  # permission or privacy refusal


def free_bytes(path):
    return shutil.disk_usage(path).free


def total_bytes(path):
    return shutil.disk_usage(path).total


def load_per_core():
    return os.getloadavg()[0] / (os.cpu_count() or 1)


def proc_processes(root="/proc"):
    """Process list from /proc when `ps` is missing. CPU and memory are not measured (0)."""
    rows = []
    try:
        names = [d for d in os.listdir(root) if d.isdigit()]
    except OSError:
        return None
    for pid in names:
        try:
            with open(os.path.join(root, pid, "cmdline"), "rb") as fh:
                cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "surrogateescape").strip()
            with open(os.path.join(root, pid, "stat"), "rb") as fh:
                stat = fh.read().decode("utf-8", "surrogateescape")
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        rows.append({"pid": int(pid), "ppid": ppid, "cpu": 0.0, "rss_kb": 0, "etime": "", "command": cmd or f"[{pid}]"})
    return rows or None


def processes():
    r = run(["ps", "-axo", "pid=,ppid=,pcpu=,rss=,etime=,command="])
    if r.rc == 127 and sys.platform.startswith("linux"):  # minimal image without procps
        return proc_processes()
    if r.rc != 0:
        return None
    rows = []
    for line in r.out.splitlines():
        f = line.split(None, 5)
        if len(f) == 6:
            rows.append({"pid": int(f[0]), "ppid": int(f[1]), "cpu": float(f[2]),
                         "rss_kb": int(f[3]), "etime": f[4], "command": f[5]})
    return rows


class Usage:
    """Which paths running processes are using: open files, working directories
    and command lines."""

    def __init__(self, open_paths, commands):
        self.paths = None if open_paths is None else sorted({key(p) for p in open_paths})
        self.commands = commands

    @staticmethod
    def proc_paths(root="/proc"):
        """Linux without lsof: each process's working directory, executable and open files.
        A process we may not inspect is skipped, which can only miss a use, so the caller
        still treats an empty result as unknown."""
        paths, me = [], str(os.getpid())
        try:
            pids = [d for d in os.listdir(root) if d.isdigit() and d != me]
        except OSError:
            return []
        for pid in pids:
            base = os.path.join(root, pid)
            links = [os.path.join(base, n) for n in ("cwd", "exe")]
            try:
                links += [os.path.join(base, "fd", f) for f in os.listdir(os.path.join(base, "fd"))]
            except OSError:
                pass
            for link in links:
                try:
                    target = os.readlink(link)
                except OSError:
                    continue
                if target.startswith("/"):
                    paths.append(target.removesuffix(" (deleted)"))
        return paths

    @classmethod
    def collect(cls):
        r = run(["lsof", "-nP", "-w", "-Fpn"], timeout=90)
        paths, pid, me = [], None, str(os.getpid())
        for line in r.out.splitlines():
            if line.startswith("p"):
                pid = line[1:]
            elif line.startswith("n/") and pid != me:
                paths.append(unescape(line[1:]))
        if r.rc == 127 and sys.platform.startswith("linux"):  # lsof is not installed
            paths, r = cls.proc_paths(), Result(0, "", "")
        # lsof exits 1 for harmless warnings; a timeout or an empty list is a failure
        ok = r.rc in (0, 1) and paths
        procs = processes()
        cmds = None if procs is None else [p["command"] for p in procs if p["pid"] != os.getpid()]
        return cls(paths if ok else None, cmds)

    def in_use(self, path):
        if self.paths is None or self.commands is None:
            return None
        commands = [key(c) for c in self.commands]
        path = key(path)
        i = bisect.bisect_left(self.paths, path)
        if i < len(self.paths) and self.paths[i] == path:
            return True
        prefix = path.rstrip("/") + "/"
        i = bisect.bisect_left(self.paths, prefix)
        if i < len(self.paths) and self.paths[i].startswith(prefix):
            return True
        return any(prefix in c or c.endswith(path) or path + " " in c for c in commands)


def modified_since(path, cutoff, budget=60):
    """Was anything under path changed after cutoff? None if unreadable or too slow."""
    deadline = time.monotonic() + budget
    stack = [path]
    try:
        if os.lstat(path).st_mtime > cutoff:
            return True
        while stack:
            if time.monotonic() > deadline:
                return None
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.stat(follow_symlinks=False).st_mtime > cutoff:
                        return True
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
    except OSError:
        return None
    return False


def dir_size(path, timeout=120):
    r = run(["du", "-skx", path], timeout=timeout)
    if r.rc not in (0, 1) or not r.out.strip():
        return None
    return int(r.out.split()[0]) * 1024
