# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Human-readable summary."""
from .analyze import GB
from .board import clean
from .system import norm


def size(n):
    return "?" if n is None else f"{n / GB:.1f} GB"


def render(snap, trend=None, grown=()):
    L = [f"Free {size(snap['free'])} of {size(snap['total'])} | load per core {snap['load_per_core']:.1f}"
         f" | agent sessions {len(snap['sessions'])}"]
    if any("sizes not measured" in n for n in snap["notes"]):
        L.append("Sizes skipped: machine busy, sizes below may be missing or from the last measurement")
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
            whole = [norm(i["path"]) + "/" for i in rows if i["kind"] == "worktree"]
            total = sum(i["bytes"] or 0 for i in rows
                        if i["kind"] == "worktree" or not norm(i["path"]).startswith(tuple(whole)))
            L += ["", f"{title}: {size(total)}"]
            L += [f"  {i['id']}  {size(i['bytes'])}  {i['kind']}  {clean(i['path'])}" for i in rows[:20]]
            if len(rows) > 20:
                L.append(f"  and {len(rows) - 20} smaller ones (scan --json lists all)")
    held = sorted((i for i in snap["items"] if i["tier"] == 0 and i["kind"] == "worktree"),
                  key=lambda i: -(i["bytes"] or 0))
    scratch = [i for i in snap["items"] if i["tier"] == 0 and i["kind"] == "agent-scratch"]
    if held:
        L += ["", "Kept, and why:"]
        L += [f"  {size(i['bytes'])}  {clean(i['path'])}" + (f"  [{clean(i['owner'])}]" if i["owner"] else "") +
              f"\n      {clean('; '.join(i['blockers']))}" for i in held[:25]]
    if scratch:
        L += ["", f"Agent scratch space, always kept: {len(scratch)} folders, "
                  f"{size(sum(i['bytes'] or 0 for i in scratch))} (scan --json lists them)"]
    if snap["processes"]:
        L += ["", "Processes worth a look (never stopped automatically):"]
        L += [f"  pid {p['pid']}  {p['finding']}  cpu {p['cpu']:.0f}%" for p in snap["processes"][:10]]
    if snap["notes"]:
        L += [""] + [f"Note: {clean(n, 400)}" for n in snap["notes"]]
    return "\n".join(L) + "\n"
