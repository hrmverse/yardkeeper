# Groundskeeper (working name)

Keeps a developer machine healthy when many coding agents share it. It watches disk,
worktrees, build output and processes, works out what is safe to remove, shows why
everything else is kept, and leaves short notices for the agent sessions that own
finished work.

Status: v0.1, local only. No licence yet, so not for distribution. The name has not been
checked for availability. Exercised on macOS only; Linux needs `lsof` and is untested.

## Quick start (Python 3.11+, git, lsof; no other dependencies)

    pip install -e .                      # or: python3 -m groundskeeper ...
    groundskeeper init --root ~/code
    groundskeeper scan                    # deletes nothing; fetches only if config says so
    groundskeeper show <id>               # details of one item
    groundskeeper tick                    # the hourly run: record, forecast, notify, report
    groundskeeper clean                   # preview orphaned build folders; --apply removes them
    groundskeeper approve <id>            # remove a reviewed item; asks you at a terminal
    groundskeeper claim PATH --owner me --why "demo Friday"
    groundskeeper schedule                # preview the hourly job; --write saves it

## Safety promise

- Unknown means keep. If usage, age, merge state or ownership cannot be established, nothing is removed.
- Unattended deletion is off by default, and even when on covers only build folders whose project no longer exists.
- Worktrees and build output need confirmation typed at a terminal. This is a speed bump, not a
  security boundary: an agent that drives a terminal could type it. Evidence is gathered again,
  and claims and processes are checked once more under a lock, just before deleting.
- Never `git worktree remove --force`, never `git worktree prune`, never signals a process.
- A worktree with ignored files that cannot be rebuilt (`.env`, keys, release builds) is kept.
- Repositories whose own git config would run programs are skipped. Roots should still only
  contain repositories you trust.
- Nothing is uploaded and there is no telemetry. Key files are never opened.

## Telling Claude Code sessions about finished work

Add `groundskeeper hook` as a `UserPromptSubmit` hook in your Claude Code settings.
Each session then receives only its own notices, marked as information rather than approval.

## Approving removals

Removal that needs a person (`groundskeeper approve <id>`, `clean --apply`) asks for your account
password through `sudo`. An agent running as your user can fake a terminal and read every id, but it
cannot type your password. If your `sudo` needs no password, approvals are refused: there would be
no proof of a person. This stops agents that follow instructions; it does not stop code that edits
the tool or runs `rm` itself (see `docs/REVIEW.md`).

## MCP server

`groundskeeper mcp` speaks MCP over stdio. Tools: `status`, `items`, `show`, `notices`, `claims`,
`claim`, `release`. It has no tool that deletes or approves; removal stays with a person
(`groundskeeper approve`, at a terminal). Everything it returns is framed as untrusted data.

## Claude Code plugin

This folder is also a plugin: skill, MCP server and the notice hook (`SessionStart` and
`UserPromptSubmit`). Installing it turns the hook on, so install it only when you want sessions
to receive notices. Nothing in it deletes anything. Try it without installing:
`claude --plugin-dir /path/to/groundskeeper`.

## Smart mode

`skills/groundskeeper/SKILL.md` teaches an agent to run the hourly round: read the report, judge the
unclear cases, ask the owning sessions, and bring decisions to you. The agent advises;
only the rules in `groundskeeper/policy.py` decide what is deletable.

## Licence

Apache License 2.0 (see `LICENSE`). Copyright 2026 HrmVerse LLC.
