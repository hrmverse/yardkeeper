# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""What changed, who caused it, and when the disk will run low."""
import json
import os
import time

from .config import home_dir

GB = 1024 ** 3


def history(limit=500):
    try:
        with open(os.path.join(home_dir(), "history.jsonl")) as fh:
            lines = fh.readlines()[-limit:]
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a half-written line after a crash
        if (isinstance(row, dict) and isinstance(row.get("ts"), (int, float))
                and isinstance(row.get("free"), (int, float)) and isinstance(row.get("sizes", {}), dict)):
            out.append(row)
    return out


def record(snapshot):
    os.makedirs(home_dir(), mode=0o700, exist_ok=True)
    row = {"ts": snapshot["ts"], "free": snapshot["free"],
           "sizes": {i["path"]: i["bytes"] for i in snapshot["items"] if i["bytes"] is not None}}
    with open(os.path.join(home_dir(), "history.jsonl"), "a") as fh:
        fh.write(json.dumps(row) + "\n")


def log_tick(snapshot, seconds, removed, auto_clean):
    """One line per run, so every "may be removed" call can be audited later."""
    row = {"ts": snapshot["ts"], "seconds": round(seconds, 1), "free": snapshot["free"],
           "load_per_core": round(snapshot["load_per_core"], 2), "auto_clean": auto_clean,
           "removed": removed, "notes": snapshot["notes"],
           "offered": [{k: i[k] for k in ("id", "kind", "path", "tier", "bytes")}
                       for i in snapshot["items"] if i["tier"]]}
    with open(os.path.join(home_dir(), "ticks.jsonl"), "a") as fh:
        fh.write(json.dumps(row) + "\n")


def forecast(rows, floor_bytes, window_hours=24, now=None):
    """Least-squares trend of free space. Returns None without enough evidence."""
    now = now or time.time()
    pts = [(r["ts"], r["free"]) for r in rows if now - r["ts"] <= window_hours * 3600]
    if len(pts) < 4 or pts[-1][0] - pts[0][0] < 2 * 3600:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    slope = sum((x - mx) * (y - my) for x, y in pts) / sum((x - mx) ** 2 for x, _ in pts)
    per_hour = slope * 3600
    free = pts[-1][1]
    if free <= floor_bytes:
        hours = 0.0
    elif per_hour >= -0.1 * GB:
        hours = None
    else:
        hours = (free - floor_bytes) / -per_hour
    return {"gb_per_hour": per_hour / GB, "hours_to_floor": hours}


def growth(rows, snapshot, minimum=GB):
    """Items that grew since the previous measurement of each."""
    last = {}
    for r in rows:
        last.update(r.get("sizes", {}))
    out = []
    for i in snapshot["items"]:
        if i["bytes"] is None:
            continue
        delta = i["bytes"] - last.get(i["path"], 0 if rows else i["bytes"])
        if delta >= minimum:
            out.append({"path": i["path"], "delta": delta, "owner": i.get("owner", "")})
    return sorted(out, key=lambda g: -g["delta"])
