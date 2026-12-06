# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Who is using the machine right now. Read only: nothing here signals a process."""
import os

from .system import norm


def _exe(command):
    first = command.strip()[1:].split('"', 1)[0] if command.strip().startswith('"') else command.strip().split(None, 1)[0] if command.strip() else ""
    return os.path.basename(first.replace("\\", "/")) or "?"


def attribute(procs, sessions):
    """Group processes by the agent session they descend from; the rest by program name.
    Returns rows sorted by CPU: {label, kind, cpu, rss_kb, count}. Memory is summed per row, so
    shared pages count more than once; treat it as a guide."""
    by_pid = {p["pid"]: p for p in procs or []}
    roots = {s["pid"]: s for s in sessions if s.get("pid")}
    rows = {}
    for p in procs or []:
        node, seen, owner = p, set(), None
        while node and node["pid"] not in seen:
            seen.add(node["pid"])
            if node["pid"] in roots:
                owner = roots[node["pid"]]
                break
            node = by_pid.get(node["ppid"])
        label, kind = (owner["name"], "session") if owner else (_exe(p["command"]), "program")
        r = rows.setdefault((kind, label), {"label": label, "kind": kind, "cpu": 0.0, "rss_kb": 0, "count": 0})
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
