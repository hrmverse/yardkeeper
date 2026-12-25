# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The quick look: free disk, load and swap, every few minutes.

The full scan can take an hour on a machine that is already struggling (it measures folders and
asks git about every worktree), so the report goes stale exactly when it is needed. This check reads
three numbers and nothing else, so it always finishes. It never deletes or stops anything. When
`watch_ask` is on it queues the same fixed-phrase notices the scan uses to every known session,
so no free text from anyone reaches a session."""
import contextlib
import hashlib
import json
import os
import time

from . import board, notify, sessions
from .config import real
from .system import free_bytes, load_per_core, processes, swap_used_percent, total_bytes

GB = 2**30
HISTORY = "vitals.jsonl"
STATE = "vitals.json"
MAX_TARGETS = 20


def vitals(cfg):
    probe = real(cfg.roots[0]) if cfg.roots else os.path.expanduser("~")
    return {"ts": time.time(), "free": free_bytes(probe), "total": total_bytes(probe),
            "load_per_core": round(load_per_core(), 2), "swap_percent": swap_used_percent()}


def recent(now, minutes=45):
    """Readings from the last few minutes, oldest first. A damaged line is skipped."""
    path = os.path.join(board.home_dir(), HISTORY)
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 64 * 1024))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            if isinstance(row.get("ts"), (int, float)) and isinstance(row.get("free"), (int, float)) \
                    and now - row["ts"] <= minutes * 60:
                out.append(row)
        except ValueError:
            continue
    return out


def drop_gb(v, past):
    """How far free disk fell over about the last half hour (0 when there is not enough history)."""
    old = [r for r in past if 20 * 60 <= v["ts"] - r["ts"] <= 45 * 60]
    return max(0.0, (old[0]["free"] - v["free"]) / GB) if old else 0.0


def decide(cfg, v, past):
    """What the readings call for. Pure: nothing is sent here."""
    free_gb = v["free"] / GB
    fell = drop_gb(v, past)
    disk = free_gb < cfg.ask_below_gb or (cfg.ask_drop_gb > 0 and fell >= cfg.ask_drop_gb
                                          and free_gb < 2 * cfg.ask_below_gb)
    # a spike is not overload: disk-heavy work (a big cleanup, an indexing run) inflates the load average for a
    # minute, so load asks only when the previous quick look, within a quarter hour, was over the line too
    last = [r for r in past if 0 < v["ts"] - r["ts"] <= 15 * 60 and isinstance(r.get("load_per_core"), (int, float))]
    load = v["load_per_core"] > cfg.ask_load_per_core and bool(last) and last[-1]["load_per_core"] > cfg.ask_load_per_core
    return {"disk": disk, "load": load, "alarm": free_gb < cfg.alarm_below_gb,
            "free_gb": round(free_gb, 1), "fell_gb": round(fell, 1)}


def item_id(code, session_id):
    return hashlib.sha256(f"{code}:{session_id}".encode()).hexdigest()[:8]


def targets(cfg):
    """Every known session that has an id (at most MAX_TARGETS)."""
    found = sessions.all_sessions(cfg, processes())
    return [s for s in found if s.get("id")][:MAX_TARGETS]


def ask(cfg, d, known=None):
    """Queue the notices that `d` calls for. Returns {code: how many sessions were newly asked}."""
    posted = {}
    for code in ("disk", "load"):
        if not d[code]:
            continue
        sent = 0
        for s in (known if known is not None else targets(cfg)):
            if board.post(s["id"], item_id(code, s["id"]), code, cfg.ask_every_hours):
                sent += 1
        posted[code] = sent
    return posted


def run(cfg, send=True):
    """One quick look. With send=False it only reports what it would do. Returns None when another
    quick look is still running (they never pile up)."""
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(board.locked("watch", wait=0.5))
    except TimeoutError:
        return None
    with stack:
        v = vitals(cfg)
        d = decide(cfg, v, recent(v["ts"]))
        result = dict(d, vitals=v, asked={}, notified=False, asked_gate=cfg.watch_ask)
        if not send:
            return result
        board.append_line(HISTORY, json.dumps({k: v[k] for k in ("ts", "free", "load_per_core", "swap_percent")}))
        if d["alarm"] and cfg.notify_owner:
            result["notified"] = notify.tell(
                [f"disk critical: {d['free_gb']:g} GB free"], cfg.ask_every_hours, name="notified-watch.json")
        if cfg.watch_ask and (d["disk"] or d["load"]):
            result["asked"] = ask(cfg, d)
        board.write(STATE, dict(result, at=v["ts"]))
        if any(result["asked"].values()) or result["notified"]:
            board.append_line("watch.log", f"{time.strftime('%F %T')} free {d['free_gb']:g} GB, "
                                           f"load/core {v['load_per_core']}, asked {result['asked']}, "
                                           f"notified {result['notified']}")
        return result


def line(result, cfg):
    """One line for a person."""
    v = result["vitals"]
    swap = v.get("swap_percent")
    wants = [c for c in ("disk", "load") if result[c]]
    out = (f"free {v['free'] / GB:.1f} GB ({100 - v['free'] * 100 // max(v['total'], 1)}% used) | "
           f"load per core {v['load_per_core']:.1f} | swap " + ("?" if swap is None else f"{swap:.0f}%"))
    if result["fell_gb"]:
        out += f" | fell {result['fell_gb']:g} GB in half an hour"
    if wants:
        out += " | calls for: " + ", ".join(wants) + (
            f" | newly asked {result['asked']}" if result["asked"] else
            "" if cfg.watch_ask else " | not sent: watch_ask is off in config.toml")
    return out
