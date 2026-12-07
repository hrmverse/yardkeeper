# Process monitor plan (owner answers, 2026-12-06)

Goals (all three): a faster machine, sessions that do not starve each other, a cooler and quieter machine.
Decisions: agents may ask "is it too busy?" (read-only advice); idle or leaked processes get a report line
plus a fixed-wording notice to the owning session; Yardkeeper never signals a process, but the report may
print the exact stop command for a clearly stuck one, for a person to type.

Phases
1. DONE: `busy.py` attribution by session, "Busy:" report line when load is high, MCP `busy` tool.
2. DONE for idle dev servers (leaked simulators and containers still open): flag dev servers, simulators, containers with no live owning session or long idle
   (low CPU for hours, no recent file or network activity). Report line + owner notice (fixed phrases in board.PHRASES).
3. Duplicate heavy work: two sessions running the same heavy command; notify both.
4. Printed stop command for a clearly stuck process (owner pid known, not protected, not another session's):
   text only, never executed by Yardkeeper; never for system, protected or other users' processes.
5. Forecast memory pressure.
Rules: unknown = keep; owners unproven = no notice; notices carry no command text or paths.

Update 2026-12-06: phase 3 (duplicate heavy jobs, notice to each owner) and phase 5 (memory note when under 15% free, with largest holders; no forecast yet) done. Running simulators are counted for information only. Leaked containers deliberately not built: Docker also hosts CI and other projects, so Yardkeeper cannot tell whose they are. Phase 4 (printed kill line) is part of the idle-server report.
