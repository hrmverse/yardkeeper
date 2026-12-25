# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Human-readable summary."""
import os
import time

from .analyze import GB
from .board import clean
from .system import norm


def size(n):
    if n is None:
        return "?"
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / 2**20:.0f} MB"


def total(rows):
    """Bytes in rows, counting a build folder inside a listed worktree once (with the worktree)."""
    whole = [norm(i["path"]) + "/" for i in rows if i["kind"] == "worktree"]
    return sum(i["bytes"] or 0 for i in rows if i["kind"] == "worktree" or not norm(i["path"]).startswith(tuple(whole)))


MERGED = {"ancestor": "merged into its main branch", "content": "its changes are already in the main branch",
          "empty": "no commits of its own yet"}


def describe(it):
    """One item in plain words: what it is, why it is kept or offered, what to do."""
    if it["kind"] == "duplicate-jobs":
        names = ", ".join(clean(o["name"], 40) for o in it["owners"])
        return (f"duplicate heavy jobs  {clean(it['program'], 40)}\n  sessions  {names}\n"
                "  These sessions are each running this kind of job now. Each gets a notice. "
                "Yardkeeper never stops jobs: the sessions decide who waits.\n")
    if it["kind"] == "idle-process":
        L = [f"idle server  {clean(it['program'], 40)}  pid {it['pid']}",
             f"  idle     about {it['idle_hours']:g} hours, using {size(it['bytes'])} of memory"]
        if it.get("owner"):
            L.append(f"  owner    {clean(it['owner'])} (runs under its session)")
        L.append("  Yardkeeper never stops programs. If you are sure it is not needed, check the pid first "
                 f"(`ps -p {it['pid']}`), then: kill {it['pid']}")
        return "\n".join(L) + "\n"
    tier = {1: "safe to remove (its project is gone)", 2: "ready for your approval", 0: "kept"}[it["tier"]]
    L = [f"{it['kind']}  {clean(it['path'])}", f"  size     {size(it['bytes'])}", f"  status   {tier}"]
    if it.get("branch"):
        L.append(f"  branch   {clean(it['branch'])}: " + MERGED.get(it.get("merged"), "work not merged yet"))
    if it.get("owner"):
        L.append(f"  owner    {clean(it['owner'])} ({clean(it.get('owner_evidence', ''))})")
    for b in it["blockers"]:
        L.append(f"  kept because  {clean(b)}")
    if it["tier"] == 2:
        L.append(f"  to remove: yardkeeper approve {it['id']}   (asks for your account password)")
    return "\n".join(L) + "\n"


def calm(load):
    return "quiet" if load < 1 else "busy" if load < 3 else "very busy"


def needs_you(snap, trend, cfg):
    """What a person has to act on, in short lines. An idle session cannot be woken from here,
    so whatever it holds is listed for the person."""
    out = []
    trees = [i for i in snap["items"] if i["kind"] == "worktree"]
    done = lambda i: i["tier"] == 2  # merged and nothing in it would be lost
    for s in snap["sessions"]:
        if s.get("status") != "idle":
            continue
        mine = [i for i in trees if i.get("owner_id") == s["id"]]
        finished, open_ = sum(map(done, mine)), sum(i.get("merged") == "no" for i in mine)
        if finished or open_:
            out.append(f"{clean(s['name'], 40)} is idle and holds {finished} removable and {open_} unmerged worktrees")
    said = {}
    for a in snap.get("answers") or []:
        said.setdefault(a["item"], []).append(a["answer"])
    unclaimed = [i for i in trees if done(i) and not i.get("owner_id")]
    nobody = [i for i in unclaimed if "not-mine" in said.get(i["id"], [])
              and not {"mine", "still-needed"} & set(said.get(i["id"], []))]
    if nobody:
        out.append(f"no session claims {len(nobody)} finished worktrees, {size(total(nobody))}: "
                   f"yardkeeper approve {' '.join(i['id'] for i in nobody)}")
    if len(unclaimed) > len(nobody):
        out.append(f"finished worktrees with no known session: {len(unclaimed) - len(nobody)} (their sessions were asked)")
    if snap["free"] < cfg.floor_gb * GB:
        out.append(f"only {size(snap['free'])} of disk is free")
    elif trend and trend["hours_to_floor"] is not None and trend["hours_to_floor"] <= 24:
        out.append(f"disk reaches your floor in about {trend['hours_to_floor']:.0f} h")
    lost = snap.get("simulators_lost")
    if lost:
        out.append(f"{lost['count']} simulators disappeared between two runs (about {time.strftime('%H:%M', time.localtime(lost['at']))}); "
                   "Yardkeeper never removes simulators. See ~/Library/Logs/CoreSimulator/CoreSimulator.log")
    gone = snap.get("protected_lost")
    if gone:
        home = os.path.expanduser("~")
        for g in gone["paths"]:
            where = "~" + g["path"][len(home):] if g["path"].startswith(home) else g["path"]
            out.append(f"protected folder lost entries between two runs (about {time.strftime('%H:%M', time.localtime(gone['at']))}): "
                       f"{clean(where, 120)} had {g['was']}, now {g['now']}. Yardkeeper never touches it")
    if snap["load_per_core"] > cfg.max_load_per_core:
        out.append("the machine is overloaded")
    swap = snap.get("swap_percent")
    if snap.get("memory_note") or (swap is not None and swap >= 80):
        out.append("memory is short" + (f" ({swap}% of swap in use)" if swap is not None else ""))
    return out


def render(snap, trend=None, grown=(), full=False):
    used = f" ({100 - snap['free'] * 100 // snap['total']}% used)" if snap.get("total") else ""
    L = [f"Report from {time.strftime('%H:%M', time.localtime(snap['ts']))}; "
         "for a quick current reading run: yardkeeper watch --show",
         f"Disk: {size(snap['free'])} free of {size(snap['total'])}{used} | machine {calm(snap['load_per_core'])}"
         f" | {len(snap['sessions'])} agent sessions"]
    safe = total([i for i in snap["items"] if i["tier"] == 1])
    asks = total([i for i in snap["items"] if i["tier"] == 2])
    if safe or asks:
        L.append(f"You can reclaim {size(safe + asks)}: {size(safe)} safe to remove, {size(asks)} after your approval"
                 " (nothing is removed without that)")
    if any("sizes not measured" in n for n in snap["notes"]):
        L.append("Sizes skipped: the machine is busy, so sizes below may be missing or from the last measurement. "
                 "Run `yardkeeper scan` again when it is quieter.")
    if trend:
        eta = trend["hours_to_floor"]
        L.append(f"Trend {trend['gb_per_hour']:+.1f} GB/h" +
                 ("" if eta is None else f" | reaches your floor in about {eta:.0f} h"))
    if grown:
        L += ["", "Grew since last check:"] + [
            f"  +{size(g['delta'])}  {clean(g['path'])}" + (f"  [{clean(g['owner'])}]" if g["owner"] else "") for g in grown[:5]]
    for title, tier in (("Safe to remove (orphaned and rebuildable)", 1), ("Ready for your approval", 2)):
        rows = sorted((i for i in snap["items"] if i["tier"] == tier), key=lambda i: -(i["bytes"] or 0))
        if rows:
            L += ["", f"{title}: {size(total(rows))}"]
            big = [i for i in rows if (i["bytes"] or 0) >= 2**20]
            L += [f"  {i['id']}  {size(i['bytes'])}  {i['kind']}  {clean(i['path'])}" for i in big[:20]]
            rest = len(rows) - min(len(big), 20)
            if rest:
                L.append(f"  and {rest} more, each under 1 MB or beyond the first 20 (yardkeeper scan --all lists every one)")
    held = sorted((i for i in snap["items"] if i["tier"] == 0 and i["kind"] == "worktree"),
                  key=lambda i: -(i["bytes"] or 0))
    scratch = [i for i in snap["items"] if i["tier"] == 0 and i["kind"] == "agent-scratch"]
    if held:
        L += ["", "Kept, and why:"]
        shown = held if full else held[:6]
        names = {s["id"]: s["name"] for s in snap["sessions"]}
        said = {}
        for a in sorted(snap.get("answers") or [], key=lambda a: a["at"]):
            said.setdefault(a["item"], {})[a["session"]] = a["answer"]
        for i in shown:
            L.append(f"  {size(i['bytes'])}  {clean(i['path'])}" + (f"  [{clean(i['owner'])}]" if i["owner"] else "") +
                     f"\n      {clean('; '.join(i['blockers']))}")
            if said.get(i["id"]):
                L.append("      answered: " + ", ".join(f"{clean(names.get(sid, sid[:8]), 30)} {w}" for sid, w in said[i["id"]].items()))
        if len(held) > len(shown):
            L.append(f"  and {len(held) - len(shown)} more, {size(total(held[len(shown):]))} "
                     "(yardkeeper scan --all lists every one)")
    if scratch:
        measured = [i for i in scratch if i["bytes"] is not None]
        L += ["", f"Agent scratch space, always kept: {len(scratch)} folders, "
                  + (size(sum(i['bytes'] for i in measured)) if measured else "size not measured this time")
                  + " (scan --json lists them)"]
    got = snap.get("answers") or []
    if got:
        names = {s["id"]: s["name"] for s in snap["sessions"]}
        what = {i["id"]: i for i in snap["items"]}
        L += ["", "Answers from sessions (last 7 days):"]
        for a in sorted(got, key=lambda a: -a["at"])[:12]:
            it = what.get(a["item"])
            thing = f"{it['kind']} {clean(it['path'])}" if it else f"notice {a['item']}"
            L.append(f"  {clean(names.get(a['session'], a['session'][:8]), 40)}: {a['answer']}  ({thing})")
    if snap.get("why_busy"):
        L += ["", f"Busy: {clean(snap['why_busy'], 300)}"]
    if snap.get("memory_note"):
        L += ["", f"Memory: {clean(snap['memory_note'], 300)}"]
    sim = snap.get("simulators") or {}
    if sim.get("count"):
        L += ["", f"Simulators running: {sim['count']}, about {size(sim['rss_kb'] * 1024)} of memory (for information; never touched)"]
    for d in (i for i in snap["items"] if i["kind"] == "duplicate-jobs"):
        L += ["", f"Same heavy job in {len(d['owners'])} sessions: {clean(d['program'], 40)} "
                  f"({', '.join(clean(o['name'], 30) for o in d['owners'])}); each gets a notice"]
    idle = sorted((i for i in snap["items"] if i["kind"] == "idle-process"), key=lambda i: -i["bytes"])
    if idle:
        L += ["", f"Idle servers (never stopped automatically): {len(idle)}, {size(sum(i['bytes'] for i in idle))} of memory"]
        L += [f"  {i['id']}  {clean(i['program'], 40)}  idle ~{i['idle_hours']:g} h  {size(i['bytes'])}"
              + (f"  [{clean(i['owner'])}]" if i["owner"] else "") for i in idle[:5]]
    t = snap.get("temp")
    if t and (t["scratch_bytes"] or t["top"]):
        L += ["", f"Temp folders: {size(t['scratch_bytes'] + t['other_bytes'])} "
                  f"({size(t['scratch_bytes'])} is agent scratch space above; nothing here is offered for removal)"]
        L += [f"  {size(r['bytes'])}  {r['age_days']:g} d old  {clean(r['path'])}" for r in t["top"][:5] if r["bytes"] >= 50 * 2**20]
    if snap["processes"]:
        L += ["", "Processes worth a look (never stopped automatically):"]
        L += [f"  pid {p['pid']}  {p['finding']}  cpu {p['cpu']:.0f}%" for p in snap["processes"][:10]]
    notes = [n for n in snap["notes"] if "sizes not measured" not in n]
    if notes:
        L += [""] + [f"Note: {clean(n, 400)}" for n in notes]
    if not any(i["tier"] in (1, 2) for i in snap["items"]):
        L += ["", "Nothing to clean up right now: everything found is in use, unfinished or too new to remove."]
    return "\n".join(L) + "\n"
