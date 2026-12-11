# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Who is using the machine right now. Read only: nothing here signals a process."""
import hashlib
import os
import re

from .system import norm


def _exe(command):
    first = command.strip()[1:].split('"', 1)[0] if command.strip().startswith('"') else command.strip().split(None, 1)[0] if command.strip() else ""
    return os.path.basename(first.replace("\\", "/")) or "?"


def _owner(p, by_pid, roots):
    node, seen = p, set()
    while node and node["pid"] not in seen:
        seen.add(node["pid"])
        if node["pid"] in roots:
            return roots[node["pid"]]
        node = by_pid.get(node["ppid"])
    return None


def attribute(procs, sessions):
    """Group processes by the agent session they descend from; the rest by program name.
    Returns rows sorted by CPU: {label, kind, cpu, rss_kb, count}. Memory is summed per row, so
    shared pages count more than once; treat it as a guide."""
    by_pid = {p["pid"]: p for p in procs or []}
    roots = {s["pid"]: s for s in sessions if s.get("pid")}
    rows = {}
    for p in procs or []:
        owner = _owner(p, by_pid, roots)
        label, kind = (owner["name"], "session") if owner else (_exe(p["command"]), "program")
        r = rows.setdefault((kind, label), {"label": label, "kind": kind, "cpu": 0.0, "rss_kb": 0, "count": 0,
                                            "id": owner.get("id", "") if owner else ""})
        r["cpu"] += p["cpu"]
        r["rss_kb"] += p["rss_kb"]
        r["count"] += 1
    return sorted(rows.values(), key=lambda r: -r["cpu"])


def why_busy(rows, load_per_core, cores, limit=3):
    """One plain sentence, or '' when there is nothing to explain."""
    top = [r for r in rows[:limit] if r["cpu"] >= 10]
    if not top:
        return ""
    whole = max(sum(r["cpu"] for r in rows), 1.0)
    parts = [f"{r['label']} ({r['cpu'] / whole * 100:.0f}%" + (f", {r['count']} processes" if r["count"] > 1 else "") + ")" for r in top]
    return f"load {load_per_core * cores:.1f} on {cores} cores; most CPU: " + ", ".join(parts)


def advice(load_per_core, cores, limit):
    """For an agent about to start something heavy. Advice only; it may be ignored."""
    busy = load_per_core > limit
    return {"busy": busy, "load": round(load_per_core * cores, 1), "cores": cores,
            "advice": "wait: other work is using the machine; check again in about 10 minutes" if busy
            else "ok to start; keep to the test and workspace slot rules"}


SERVERS = re.compile(r"\b(vite|webpack-dev-server|next dev|next-server|uvicorn|gunicorn|http\.server|storybook|"
                     r"flutter_tools|jupyter-lab|jupyter-notebook|nodemon|ts-node-dev)\b")


def etime_hours(etime):
    """ps elapsed time ([[dd-]hh:]mm:ss) in hours, or None."""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", etime.strip())
    if not m:
        return None
    d, h, mi, sec = (int(x or 0) for x in m.groups())
    return d * 24 + h + (mi + sec / 60) / 60


def idle_servers(procs, sessions, min_hours=6.0, min_mb=50, me=None):
    """Dev servers that have used almost no CPU for hours. Report only. A finding is attributed to
    a session only when the process descends from that session's own process; a parentless one is
    reported without an owner and nobody is notified. The stop command is text for a person."""
    by_pid = {p["pid"]: p for p in procs or []}
    roots = {s["pid"]: s for s in sessions if s.get("pid")}
    me = os.getpid() if me is None else me
    out = []
    for p in procs or []:
        hours = etime_hours(p["etime"])
        if (p["pid"] == me or hours is None or hours < min_hours or p["cpu"] >= 1.0
                or p["rss_kb"] < min_mb * 1024 or not SERVERS.search(p["command"])):
            continue
        owner = _owner(p, by_pid, roots)
        out.append({"id": hashlib.sha1(f"idle:{p['pid']}:{p['command']}".encode()).hexdigest()[:8], "pid": p["pid"],
                    "program": _exe(p["command"]), "idle_hours": round(hours, 1), "rss_kb": p["rss_kb"],
                    "owner": owner["name"] if owner else "", "owner_id": owner["id"] if owner else ""})
    return out


# Heavy jobs two agents should not run at once. Only the top of each job counts (its workers
# are children of the same kind), so one pytest with eight workers is one job.
HEAVY = {
    "python tests": re.compile(r"\b(pytest|py\.test)\b|-m (pytest|unittest)\b"),
    "flutter tests": re.compile(r"\bflutter(_tools\.snapshot)?\b.*\btest\b|\bflutter test\b"),
    "iOS or macOS build": re.compile(r"\bxcodebuild\b"),
    "gradle build": re.compile(r"\bgradlew?\b.*\b(build|assemble|test)\b"),
    "JavaScript tests or build": re.compile(r"\b(jest|vitest|playwright)\b|\b(npm|pnpm|yarn) (run )?(test|build)\b"),
    "rust build": re.compile(r"\bcargo (build|test)\b"),
}


def duplicate_jobs(procs, sessions, me=None):
    """Heavy jobs of the same kind running for two or more different sessions. Advice only:
    the owners are told, nothing is stopped. Jobs whose owner is unknown are ignored."""
    by_pid = {p["pid"]: p for p in procs or []}
    roots = {s["pid"]: s for s in sessions if s.get("pid")}
    me = os.getpid() if me is None else me
    found = {}
    for p in procs or []:
        if p["pid"] == me:
            continue
        for kind, rx in HEAVY.items():
            if not rx.search(p["command"]):
                continue
            parent = by_pid.get(p["ppid"])
            if parent and rx.search(parent["command"]):
                break  # a worker of a job already counted
            owner = _owner(p, by_pid, roots)
            if owner and owner.get("id"):
                f = found.setdefault(kind, {})
                f.setdefault(owner["id"], {"name": owner["name"], "cpu": 0.0})["cpu"] += p["cpu"]
            break
    out = []
    for kind, owners in sorted(found.items()):
        if len(owners) >= 2:
            out.append({"id": hashlib.sha1(f"dupe:{kind}".encode()).hexdigest()[:8], "kind": kind,
                        "owners": [{"id": i, "name": o["name"]} for i, o in sorted(owners.items())]})
    return out


SIM = re.compile(r"CoreSimulator/Devices/([0-9A-F-]{36})/")


def simulators(procs):
    """Simulators that are running, for information. Never a finding: Yardkeeper cannot tell
    whose they are, and the owner's own simulators are never touched."""
    seen = {}
    for p in procs or []:
        m = SIM.search(p["command"])
        if m:
            seen[m.group(1)] = seen.get(m.group(1), 0) + p["rss_kb"]
    return {"count": len(seen), "rss_kb": sum(seen.values())}


def memory_note(free_percent, rows):
    """A line when memory is short: how much is free and who holds the most."""
    if free_percent is None or free_percent >= 15:
        return ""
    top = sorted((r for r in rows if r["rss_kb"] > 0), key=lambda r: -r["rss_kb"])[:3]
    who = ", ".join(f"{r['label']} ({r['rss_kb'] / 2**20:.1f} GB)" for r in top)
    return f"only {free_percent}% of memory is free" + (f"; largest: {who}" if who else "")
