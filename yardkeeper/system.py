# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Facts about the machine. Anything that cannot be established returns None,
and None is never treated as "safe"."""
import bisect
import json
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


WINDOWS = sys.platform == "win32"
if WINDOWS:
    # CreateProcess looks in the current folder first, so a repository holding a git.exe or
    # powershell.exe would run in place of the real one
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"


def extended(path):
    """Windows: the \\\\?\\ form lets calls work past 260 characters. Elsewhere unchanged."""
    path = str(path)
    if WINDOWS and len(path) >= 240 and os.path.isabs(path) and not path.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
    return path


def long_form(path):
    """Windows: expand 8.3 short names (JOSE~1) and drop trailing dots and spaces, which the
    file system ignores, so two spellings of one folder compare equal. Best effort."""
    if not WINDOWS:
        return path
    parts = path.replace("\\", "/").split("/")
    path = "/".join(p.rstrip(". ") if p not in (".", "..") else p for p in parts)
    if "~" in path:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetLongPathNameW(path, buf, 32768):
            return buf.value
    return path


def norm(path):
    """Forward slashes and no long-path prefix on Windows, so every comparison below can
    split on "/". Elsewhere a backslash is an ordinary file-name character, so leave it."""
    path = str(path)
    if WINDOWS:
        for prefix in ("\\\\?\\UNC\\", "\\\\?\\"):
            if path.startswith(prefix):
                path = ("\\\\" if "UNC" in prefix else "") + path[len(prefix):]
                break
        path = path.replace("\\", "/")
    return path


def is_link(path):
    """Symlink, or on Windows a junction or any other reparse point: following one
    while deleting could remove something outside the folder."""
    if os.path.islink(path):
        return True
    if WINDOWS:
        try:
            return bool(os.lstat(path).st_file_attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
        except (OSError, AttributeError):
            return False
    return False


def within(path, parent):
    path, parent = norm(path), norm(parent)
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def key(path):
    """Comparison form for protection checks. macOS volumes usually ignore case and
    Unicode normalisation, so compare that way everywhere: over-protecting is safe."""
    return unicodedata.normalize("NFC", norm(long_form(norm(path)))).casefold()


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
    if WINDOWS:
        drive = os.path.splitdrive(path)[0]
        if drive and not os.path.exists(drive + "\\"):
            return None  # drive not present right now (removable or network)
    path = norm(path)
    parts = path.split("/")
    if len(parts) > 2 and parts[1] == "Volumes" and not os.path.ismount("/".join(parts[:3])):
        return None  # unplugged drive
    if len(parts) > 1 and parts[1] in ("mnt", "media", "net", "run") and not os.path.exists(path):
        return None  # may be a share that is not mounted right now
    try:
        os.stat(extended(path))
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
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except (AttributeError, OSError):  # Windows has no load average: never report "busy"
        return 0.0


def pid_alive(pid):
    """Is a process with this id running? (os.kill(pid, 0) is NOT a probe on Windows:
    signal 0 is CTRL_C_EVENT there.)"""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = k32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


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


def windows_processes():
    """Process list through PowerShell's CIM. CPU and memory are not measured (0)."""
    cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
           "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,CommandLine,Name "
           "| ConvertTo-Json -Compress")
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                         "powershell.exe")
    r = run([shell if os.path.exists(shell) else "powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], timeout=60)
    if r.rc != 0 or not r.out.strip():
        return None
    try:
        data = json.loads(r.out)
    except ValueError:
        return None
    rows = []
    for p in data if isinstance(data, list) else [data]:
        try:
            rows.append({"pid": int(p["ProcessId"]), "ppid": int(p["ParentProcessId"]), "cpu": 0.0, "rss_kb": 0,
                         "etime": "", "command": str(p.get("CommandLine") or p.get("Name") or "")})
        except (KeyError, TypeError, ValueError):
            continue
    return rows or None


def processes():
    if WINDOWS:
        return windows_processes()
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


def memory_free_percent():
    """Percent of memory the system can still hand out, or None when it cannot be told."""
    try:
        if sys.platform == "darwin":
            m = re.search(r"free percentage:\s*(\d+)%", run(["memory_pressure", "-Q"], timeout=10).out)
            return int(m.group(1)) if m else None
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo") as fh:
                info = dict(line.split(":", 1) for line in fh if ":" in line)
            return round(int(info["MemAvailable"].split()[0]) * 100 / int(info["MemTotal"].split()[0]))
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        pass
    return None


def swap_used_percent():
    """Percent of swap in use, or None when it cannot be told or there is none."""
    try:
        if sys.platform == "darwin":
            m = re.search(r"total = ([\d.]+)M\s+used = ([\d.]+)M", run(["sysctl", "vm.swapusage"], timeout=10).out)
            total, used = (float(m.group(1)), float(m.group(2))) if m else (0, 0)
        elif sys.platform.startswith("linux"):
            with open("/proc/meminfo") as fh:
                info = dict(line.split(":", 1) for line in fh if ":" in line)
            total = int(info["SwapTotal"].split()[0])
            used = total - int(info["SwapFree"].split()[0])
        else:
            return None
        return round(used * 100 / total) if total else None
    except (OSError, KeyError, ValueError):
        return None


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

    @staticmethod
    def psutil_paths(timeout=90):
        """Windows: each process's working directory, executable and open files, gathered by a
        helper process with a deadline (psutil can block on some handles). Without psutil, or
        on a timeout, nothing can be said: the result is unknown (None) and everything is kept."""
        r = run([sys.executable, "-m", "yardkeeper.winprobe"], timeout=timeout)
        if r.rc != 0 or not r.out.strip():
            return None
        try:
            data = json.loads(r.out)
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("unreadable") != 0:
            return None  # a process of this user could not be inspected: it might hold the folder
        return [p for p in data.get("paths", []) if isinstance(p, str)] or None

    @classmethod
    def collect(cls):
        if WINDOWS:
            procs = processes()
            cmds = None if procs is None else [p["command"] for p in procs if p["pid"] != os.getpid()]
            return cls(cls.psutil_paths(), cmds)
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
                    if e.is_dir(follow_symlinks=False) and not (WINDOWS and is_link(e.path)):
                        stack.append(e.path)
    except OSError:
        return None
    return False


def walk_size(path, timeout=120):
    """Size in bytes by walking, for systems without `du`. None if it takes too long."""
    deadline = time.monotonic() + timeout
    total, stack = 0, [path]
    while stack:
        if time.monotonic() > deadline:
            return None
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if not is_link(e.path):
                                stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def dir_size(path, timeout=120):
    if WINDOWS:
        return walk_size(path, timeout)
    r = run(["du", "-skx", path], timeout=timeout)
    if r.rc == 127:
        return walk_size(path, timeout)
    if r.rc not in (0, 1) or not r.out.strip():
        return None
    return int(r.out.split()[0]) * 1024
