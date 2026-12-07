# Goal: no friction for a new user (set 2026-12-06 by the owner)

A person who has never seen Yardkeeper should install it, understand what it found within a minute,
trust that nothing is removed without them, and see the value (space and time saved) without reading docs.
Great, intuitive UX; clear value; zero jargon.

## Method
Walk the real product as a new user (first run, each command, each error path) on a large real machine,
write down every moment of confusion, fix it, add a regression test, repeat until a pass finds none.

## Pass 1 (2026-12-06) found and fixed
- `yardkeeper` with no command printed an argparse error -> now a short welcome naming `start`.
- First run was silent for ~2 minutes -> now prints each stage to stderr.
- The report listed 25 kept items -> top 6 by size plus "and N more, X GB (scan --all lists every one)".
- Tiny (<1 MB) offered items cluttered the list -> folded into a count.
- Header said "load per core 0.7" -> "Disk: 210 GB free of 926 GB (78% used) | machine quiet | 7 agent sessions".
- "Next steps" used a placeholder id -> uses a real, safe id (orphaned build folders first).
- `show` before any scan said "run tick" -> "No scan yet. Run `yardkeeper start`".
- Unknown id error -> says ids change and how to list current ones.
- `schedule` dumped a plist -> plain two-step explanation; `--show` prints the files.
- `clean` without `--apply` ended without saying nothing was removed -> says so, and how to proceed.

## Pass 2 (2026-12-06, small and busy machine, empty result) found and fixed
- On a busy machine the first run showed no sizes, so no value -> `start` measures anyway (the user is waiting for it).
- "0 MB of scratch" when sizes were skipped -> says "size not measured this time".
- "Sizes skipped" and "Note: machine is busy" said the same thing twice -> once, with what to do ("run scan again when quieter").
- A report with nothing to offer ended silently -> "Nothing to clean up right now: everything found is in use, unfinished or too new to remove."

## Pass 3 (2026-12-06) found and fixed
- Approval refusals now say what to do (open your own terminal; remove the sudo no-password line; retry), not only what failed.
- The slow stage names how many folders it is measuring and prints progress every 15, so a long first run is not silent.
- README gives a pipx-from-git install line while the repo is private.

## Real Windows check (2026-12-07, Azure test VM, since deleted)
`approve` now works on Windows Server 2022 from a plain console: password prompt, accept and refuse, lockout reason shown.
Found and fixed: it stopped for missing repository folders before asking; refusals gave no reason; paste over remote desktop
delivered one character (now read as one console line); wrong tries count towards Windows lockout (now said in the prompt).

## Still open
- Needs the owner's yes: make the repo public, publish to PyPI (so `pipx install yardkeeper` works).
- Real-machine check (owner): Cursor `setup cursor --write` (writes hooks; not installed on this Mac by decision).
- CI is green on all four systems after the Windows test fix (a getuid call in a test).
- The first run still takes about 2 minutes on a very large machine; it now says what it is measuring and how far along it is.
