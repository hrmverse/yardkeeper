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
