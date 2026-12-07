# Yardkeeper (working name)

Keeps a developer machine healthy when many coding agents share it. It watches disk,
worktrees, build output and processes, works out what is safe to remove, shows why
everything else is kept, and leaves short notices for the agent sessions that own
finished work.

Status: v0.1, Apache-2.0. Tested on macOS, Linux and Windows in CI; Windows approval and
Cursor integration are not yet checked on real machines.

## Try it in one minute

    git clone https://github.com/hrmverse/yardkeeper && cd yardkeeper
    python3 -m yardkeeper start

That finds your repositories, saves a safe starting config, and prints what Yardkeeper sees:
how much you could reclaim, what is held back and why. It deletes nothing and installs nothing.
Or install it once with `pipx install git+https://github.com/hrmverse/yardkeeper` (needs access to the repository
while it is private). `pipx install yardkeeper` and `uvx yardkeeper start` come when it is published.

Then, only if you want them:

    yardkeeper show <id>               # one item in plain words
    yardkeeper schedule --write        # hourly report in the background; prints the one command to start it
    yardkeeper approve <id>            # remove one reviewed item; asks for your account password
    yardkeeper claim PATH --owner me --why "demo Friday"   # keep a folder out of every cleanup
    yardkeeper setup cursor            # connect Cursor (Claude Code: see the plugin section)

Python 3.11 or newer and git are the only requirements (plus `psutil`, installed for you, on Windows).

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
- The temp folders (`/tmp`, the system temp folder) are listed in the report so you can see where space went; nothing in them is ever offered for removal. Switch off with `temp_report = false`.
- Nothing is uploaded and there is no telemetry. Key files are never opened.

## Telling Claude Code sessions about finished work

Add `yardkeeper hook` as a `UserPromptSubmit` hook in your Claude Code settings.
Each session then receives only its own notices, marked as information rather than approval.

## Supported systems and agents

| | macOS | Linux | Windows |
|---|---|---|---|
| Reports, hourly job | yes (launchd) | yes (systemd) | yes (Task Scheduler) |
| Open-file and process checks | `lsof`, `ps` | `lsof`, or `/proc` without it | `psutil` (installed with the package) |
| Approval of removals | `sudo` password | `sudo` password | Windows account password |
| Tested in CI | yes | yes | yes |

Windows notes: `yardkeeper schedule --write` writes a Task Scheduler file, then run the `schtasks /Create ...`
line it prints. Without `psutil` nothing can be said about open files, so everything is kept (report only).
Machine load is not measured on Windows, so a busy machine is never detected. Test coverage on Windows is
automated; the account-password check (`LogonUserW`) is covered by tests with the Windows call faked, so try
`approve` once by hand on your machine.

| Agent | Reports | Notices and ownership |
|---|---|---|
| Claude Code | yes | plugin: skill, MCP server, hook; sessions found from Claude's own session files |
| Cursor | yes | `yardkeeper setup cursor --write` adds an MCP server entry, a rule and hooks under `~/.cursor`. Cursor's hook output does not always reach the model, so the rule also tells the agent to call the `notices` tool. |
| Codex, aider, Gemini CLI, opencode, goose | yes | recognised as running processes only; they can use the MCP server |

On Windows use `py -m yardkeeper mcp` as the MCP command in your agent's config.

## Approving removals

Removal that needs a person (`yardkeeper approve <id>`, `clean --apply`) asks for your account
password through `sudo`. An agent running as your user can fake a terminal and read every id, but it
cannot type your password. If your `sudo` needs no password, approvals are refused: there would be
no proof of a person. This stops agents that follow instructions; it does not stop code that edits
the tool or runs `rm` itself (see `docs/REVIEW.md`).

## MCP server

`yardkeeper mcp` speaks MCP over stdio. Tools: `status`, `items`, `show`, `notices`, `claims`,
`claim`, `release`. It has no tool that deletes or approves; removal stays with a person
(`yardkeeper approve`, at a terminal). Everything it returns is framed as untrusted data.

## Claude Code plugin

This folder is also a plugin: skill, MCP server and the notice hook (`SessionStart` and
`UserPromptSubmit`). Installing it turns the hook on, so install it only when you want sessions
to receive notices. Nothing in it deletes anything. Try it without installing:
`claude --plugin-dir /path/to/yardkeeper`.

## Smart mode

`skills/yardkeeper/SKILL.md` teaches an agent to run the hourly round: read the report, judge the
unclear cases, ask the owning sessions, and bring decisions to you. The agent advises;
only the rules in `yardkeeper/policy.py` decide what is deletable.

## Licence

Apache License 2.0 (see `LICENSE`). Copyright 2026 HrmVerse LLC.
