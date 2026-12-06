# Adversarial review, 2026-12-05

One independent reviewer acting as a three-person hostile panel (data loss, security,
new user on macOS/Linux) read v0.1 and reproduced failures in throwaway repositories.
Verdict then: not safe to distribute.

| # | Finding | Resolution | Test |
|---|---|---|---|
|1|`showUntrackedFiles=no` hid ignored files|forced `--untracked-files=normal`|yes|
|2|assume-unchanged / skip-worktree edits destroyed|block on hidden files|yes|
|3|non-ASCII paths looked unused|UTF-8 locale and lsof unescaping|yes|
|4|wrong config types widened deletion|type check every key|yes|
|5|`build/` could hold databases, keystores, nested repos|content check|yes|
|6|build output removed under a running program|block while worktree or session is active|yes|
|7|letter case dodged claims and protection|case and Unicode insensitive|yes|
|8|claim or process during checks ignored|last look under a claim lock|yes|
|9|repository config ran commands|skip such repositories; fetch off by default|yes|
|10|commits only in worktree reflog lost|block on stranded commits|yes|
|11|partial deletion reported as kept|audit before; report PARTIAL; refuse mounts|partial: yes; mounts: no|
|12|empty or relative project path counted as orphan|require absolute; unmounted shares unknown|yes|
|13|text injection into agent context|notices are fixed phrases plus item id|yes|
|14|report lines could be forged|strip unprintable characters|yes|
|15|"needs a person" is only a tty check|documented as a speed bump. A real boundary is still open|existing|
|16|relative root in scheduled job|stored absolute|no|
|dx|totals double counted; `clean` scanned everything; slow|fixed; fixed; size cache added (speed not re-measured)|no|
|dx|`make` remove command could expand `$(...)`|refuse such paths|no|

Still open: no licence (owner decision); Linux untested; item 15; `show` prints paths
an agent will read, so paths remain untrusted text there.

The fixes have not had a second independent review.

## Edge cases to cover next
Submodule worktrees; bare repositories; worktrees on external drives; repositories with
SHA-256 objects; shallow clones; process owned by another user (lsof cannot see it);
containers bind-mounting a worktree (invisible to lsof on macOS); clock changes; disk
full while writing state.

## Test plan before any release
1. Unit and integration tests above on macOS and Linux CI.
2. A week of `tick` with `auto_clean = false`; every tier 1 and 2 item checked by hand.
3. Fault injection: kill during deletion, full disk, unreadable folders.
4. Second hostile review of policy.py and actions.py.

## Second review (2026-12-06, independent reviewer given only the code)

Seventeen verified findings; all fixed with a regression test each, except the limits listed below.

| # | Finding | Fix |
|---|---|---|
| 1 | `clean --apply` deleted with no gate; the skill told agents to run it | needs proof of a person; skill now says previews only |
| 2 | config, `last_scan.json`, claims are writable by any agent of the same user | auto-clean only touches Xcode-named folders inside a folder called `DerivedData`; state files 0600; `approve` re-verifies against git, not the saved scan |
| 3 | a typed confirmation or pty is not an approval boundary | `approve` and `clean --apply` need the account password through `sudo -k` / `sudo -v`; refused if sudo needs none (see `approval.py`) |
| 4 | newline in a worktree path forged a record | `git worktree list --porcelain -z` |
| 5 | hook and MCP ran with the working directory on `sys.path` | `python3 -P` |
| 6 | terminal escapes reached the human through notes and errors | cleaned where rendered and where printed |
| 7, 8 | per-worktree git config could run programs during `approve` | checked per worktree and again at approval; more settings covered |
| 9 | inherited `GIT_*` variables aimed git at another repository | all `GIT_*` dropped |
| 10 | a volume mounted at the target would be emptied | mount-point check on the target |
| 11 | a branch with no commits was announced as finished work | reflog check: "no commits yet" blocks |
| 12 | orphan detection trusted a missing path on an unmounted volume | nearest existing ancestor must be on the same device |
| 13 | MCP `items` returned empty reasons | uses `blockers` |
| 14 | claims could freeze everything or inject text into other agents | cap 72 h, no whole-home or root claims, `why` not shown to other agents |
| 15 | damaged state files stopped every run | damaged claims stop removal only; bad history rows ignored; fsync |
| 16 | locks could hang callers; a bad command template crashed | 30 s lock timeout; template errors are refusals |
| 17 | unescaped paths in the systemd unit | refused if they hold special characters |

Limits that remain, by design or by the nature of one shared user account:
- An agent running as the same user can still edit this tool or run `rm`. Nothing here stops that.
  The password proof stops agents that follow instructions; the notices and the skill are the other half.
- MCP `release` and `notices` identify callers by the names they give. Session identity is not authenticated.
- In a development checkout the hourly job runs code from a folder agents can write. Install it from a
  package for a stricter setup.
- `merge-tree --write-tree` writes objects into the repository (needs git 2.38 or later; older gives "unknown", which keeps).

## Third review (2026-12-06): Windows layer and Cursor/MCP, two independent read-only reviewers

All findings fixed, each with a regression test; CI green on Linux, macOS and Windows.

- Cursor/MCP: hooks run with `-P` and a 5 s timeout; `setup`/`schedule --write` refuse links and write all-or-none;
  claim reasons no longer reach other agents; owner ids are not exposed over MCP; ids shorter than 16 characters
  cannot own a path; claims and presence are bounded (a full board refuses newcomers, never forgets sessions);
  the JSON-RPC loop survives bad input; logs rotate instead of growing forever.
- Windows: approval reads the account from the process token; a process of the user's that cannot be inspected makes
  the answer "unknown" (keep); removal renames the folder first (fails if anything holds it) and refuses junctions
  inside; chmod never follows links; exe lookup ignores the current folder; short-name and trailing-dot spellings
  compare equal; PowerShell output is UTF-8; job-file path checks cover `; ! '`.
- Known limits: memory-mapped files are caught by the rename step, not by the probe; Claims are self-identified, so
  one agent can release another's claim if it knows the owner string; same-user hostile code can still bypass the tool.
