# Yardkeeper

Keeps a developer machine healthy when many coding agents share it. It watches disk,
worktrees, build output and processes, works out what is safe to remove, shows why
everything else is kept, and leaves short notices for the agent sessions that own
finished work.

Status: v0.1, Apache-2.0. Tested on macOS, Linux and Windows in CI; Windows approval checked on
Windows Server 2022. It reminds sessions about unmerged work, asks the heaviest ones to ease
memory, collects their one-word answers, and has a page (`yardkeeper ui`) to see every session and
send notes. Of the agent connections, only Claude Code has been checked in the real program;
Cursor, Codex, Antigravity and the page's password check are built from their documented
formats and tests, and not yet seen in the real apps.

## Install

You need **git** and **Python 3.11 or newer**. Nothing else.

| System | Run this |
|---|---|
| Any system, with pipx | `pipx install yardkeeper` (or `pip install yardkeeper`), then `yardkeeper setup` |
| macOS, Linux | `git clone https://github.com/hrmverse/yardkeeper && python3 yardkeeper/install.py` |
| Windows | `git clone https://github.com/hrmverse/yardkeeper; py yardkeeper\\install.py` |

The installer makes its own Python environment, adds a `yardkeeper` command, then finds your coding
agents, shows exactly what it would change, and asks before changing anything. Missing Python? `brew install python`,
`winget install Python.Python.3.12`, or your Linux package manager. Debian and Ubuntu also need
`python3-venv`.

## Use

    yardkeeper start                 # look around (reads only)
    yardkeeper show <id>             # why one item is kept or offered
    yardkeeper approve <id>          # remove one reviewed item; asks for your account password
    yardkeeper schedule --write      # hourly report; prints the one command that starts it
    yardkeeper claim PATH --owner me --why "demo Friday"   # keep a folder out of every cleanup
    yardkeeper doctor                # is everything set up and connected?

## Coding agents

    yardkeeper setup                 # every agent found: shows the changes, asks, applies
    yardkeeper setup cursor          # just one
    yardkeeper setup --remove        # disconnect again

| Agent | `setup` name | Tools and skill | Reminders |
|---|---|---|---|
| Claude Code | `claude` | yes | session start, each prompt, and before it finishes a turn |
| Codex CLI | `codex` | yes | session start and each prompt, after you trust them with `/hooks` |
| Cursor | `cursor` | yes | session start only |
| Gemini CLI | `gemini` | yes | no |
| VS Code / GitHub Copilot | `copilot` | yes | no |
| Devin Desktop (Windsurf) | `devin` | yes | no |
| opencode | `opencode` | yes | no |
| Antigravity | `antigravity` | yes | each model call, and before it stops |

Then ask the agent to "run a Yardkeeper round". Reminders are off unless you say yes (or pass
`--notices`). `setup` changes only its own entry, keeps a `.yardkeeper-backup` copy of each file it
edits, and leaves alone any file it cannot parse, telling you what to add by hand.

With reminders on, the hourly run also follows up on work that is not merged yet, once the
session that owns it is idle (Claude Code reports this; Codex, Cursor and Antigravity are recorded
as idle by their stop hook). A pending reminder
holds Claude Code for one extra turn before it stops, at most once per `remind_every_hours`
(`remind_on_stop = false` turns that off). A session that is already idle cannot be woken, so the
report starts with **Needs you**, and a desktop notification says the same on macOS and Linux
(`notify_owner = false` turns it off). Run `yardkeeper setup` again to add the new hook.

Sessions can answer a reminder with one fixed word (`yardkeeper reply <item> <word> --session <id>`,
or the `reply` tool): `done`, `mine`, `not-mine`, `still-needed` or `nothing-running`. Answers show in
the report, and `mine`, `not-mine` and `still-needed` stop that reminder for a while. Two more
reminders use them:

- When memory or load is short (swap 80% or more, little free memory, or load above
  `max_load_per_core`), the three sessions using the most memory are asked to run fewer workers and
  stop simulators, servers and browsers they are not using. Nothing is stopped for them.
- A finished worktree with no known owner is asked about in every session working in that
  repository (or every known session, when none is). If a session says `not-mine` and nobody says
  `mine` or `still-needed`, **Needs you** gives you the `yardkeeper approve` command for it.

Answers are fixed words so that no session's free text ever reaches another session or the report.

## The yard (`yardkeeper ui`)

    yardkeeper ui            # opens a page on this computer; Ctrl+C closes it

One page with the machine's disk, swap and load, every agent session (agent, name, repository,
branch, memory, CPU, worktrees, last answer), a Connect button for each agent found (it shows the
exact changes first), and a note box with ready ideas: ease memory, cool the CPU, free disk space,
merge and tidy, status check. A note goes to all or chosen sessions as a message from you.

- It listens on 127.0.0.1 only and needs the random link it prints; it deletes nothing and stops nothing.
- Sending asks for your account password, because any program running as you could start the page
  too. `ui_send_check = "none"` in `config.toml` turns that off.
- A busy session reads a note at its next step; Claude Code and Antigravity also read it before
  they finish a turn. An idle session reads it when you next use it: Yardkeeper cannot wake one.

Checked on Linux, macOS and Windows with the real programs, without logging in (`agents` workflow,
December 2026):

- Claude Code and Codex CLI, in real sessions against a stand-in model: a queued reminder reaches
  the model. Claude Code also runs a Yardkeeper tool. For Codex the check skips the `/hooks` trust
  step you would do yourself.
- Cursor's command-line agent lists the 9 tools. The reminder command works in the shell Cursor
  documents; it has not been seen arriving inside a signed-in Cursor session.
- Gemini CLI and opencode report the server connected; Copilot CLI lists it.
- Devin Desktop is set up from its documented file format and not checked in the program.
- Antigravity is set up from its documented hook and MCP formats and not checked in the program.

On Windows, Cursor's command-line agent started from Git Bash runs hooks with the wrong shell (a
Cursor bug reported on its forum), so reminders may not appear there.

Gemini CLI starts MCP servers only in folders you have trusted; elsewhere it shows them as disabled.

## Coordinating sessions in practice

Real excerpts (window background removed) from a Mac shared by six coding-agent sessions. One
session runs the hourly round: it reads disk, load and each session's state, removes nothing of
anyone else's, and reminds only sessions that have gone idle.

![The round: free disk and load, which sessions are busy, idle or waiting, no reminders repeated](docs/img/coordination-1-check.png)

A session that got the reminder cleaned up its own finished worktrees (about 4 GB), checked their
commits were safe, and kept the ones still needed:

![The reply: three finished worktrees removed by their owner, four kept until a merge lands](docs/img/coordination-2-reply.png)

When the disk ran low, the owner asked one session to get everyone tidying. Each session removed only
its own finished worktrees and said why it kept the rest; two replies took free space from 66 GB to 87 GB:

![One session asks six others to clean up; two report what they removed and what they kept](docs/img/coordination-3-ask.png)

## AI advice (optional, off by default)

Yardkeeper decides with fixed rules. If you want a second opinion built in, it can ask Claude:

    python3 yardkeeper/install.py --ai      # adds the Anthropic SDK
    export ANTHROPIC_API_KEY=...            # or: ant auth login
    yardkeeper advise --show                # exactly what would be sent; sends nothing
    yardkeeper advise                       # asks first, then prints recommendations

- **Sent:** item kind, size, why it is kept, merge state, folder and session names (`--no-names`
  leaves names out), free space. Never file contents.
- **Advice only:** it cannot delete, and cannot make a kept item removable. The answer is checked
  against the scan before you see it.
- **Cost:** billed to your API account; the token count and an estimate are printed each time. It
  never runs from the hourly job. Set `ai_enabled = true` to skip the question, `ai_model` to change
  the model (default `claude-opus-5-5`). One real run on a 20-item scan (December 2026) cost about
  6 cents and returned advice that sent every item back to its owning session.

## Uninstall

    python3 yardkeeper/install.py --uninstall

This disconnects the agents and removes the program; your reports stay in `~/.yardkeeper`. To stop an
hourly report: macOS `launchctl bootout gui/$(id -u)/dev.yardkeeper.tick`, Linux
`systemctl --user disable --now yardkeeper.timer`, Windows `schtasks /Delete /TN Yardkeeper /F`.

## Safety promise

- Unknown means keep. If usage, age, merge state or ownership cannot be established, nothing is removed.
- Unattended deletion is off by default, and even when on covers only build folders whose project no longer exists.
- Worktrees and build output need a person: your account password, typed at a terminal (see
  "Approving removals" for its limits). Evidence is gathered again, and claims and processes are
  checked once more under a lock, just before deleting.
- Never `git worktree remove --force`, never `git worktree prune`, never signals a process.
- A worktree with ignored files that cannot be rebuilt (`.env`, keys, release builds) is kept.
- Repositories whose own git config would run programs are skipped. Roots should still only
  contain repositories you trust.
- The temp folders (`/tmp`, the system temp folder) are listed in the report so you can see where space went; nothing in them is ever offered for removal. Switch off with `temp_report = false`.
- Nothing is uploaded and there is no telemetry, unless you run `yardkeeper advise` (see below).
  Key files are never opened.

## Supported systems

| | macOS | Linux | Windows |
|---|---|---|---|
| Reports, hourly job | yes (launchd) | yes (systemd) | yes (Task Scheduler) |
| Open-file and process checks | `lsof`, `ps` | `lsof`, or `/proc` without it | `psutil` (installed with the package) |
| Approval of removals | `sudo` password | `sudo` password | Windows account password |
| Tested in CI | yes | yes | yes |

Linux notes: the hourly report is a systemd user timer. On a server, run `loginctl enable-linger`
as well, or the timer stops when you log out.

Windows notes: `yardkeeper schedule --write` writes a Task Scheduler file, then run the `schtasks /Create ...`
line it prints. Without `psutil` nothing can be said about open files, so everything is kept (report only).
Machine load is not measured on Windows, so a busy machine is never detected. Test coverage on Windows is
automated, with the account-password check (`LogonUserW`) faked in tests; it was also checked by hand on
Windows Server 2022.

## Approving removals

Removal that needs a person (`yardkeeper approve <id>`, `clean --apply`) asks for your account
password through `sudo`. An agent running as your user can fake a terminal and read every id, but it
cannot type your password. If your `sudo` needs no password, approvals are refused: there would be
no proof of a person. This stops agents that follow instructions; it does not stop code that edits
the tool or runs `rm` itself (see `docs/REVIEW.md`).

## MCP server

`yardkeeper mcp` speaks MCP over stdio. Tools: `status`, `busy`, `items`, `show`, `notices`, `hello`,
`claims`, `claim`, `release`. It has no tool that deletes or approves; removal stays with a person
(`yardkeeper approve`, at a terminal). Everything it returns is framed as untrusted data.

## Claude Code plugin

`yardkeeper setup claude` is the recommended way to connect. This folder is also a Claude Code plugin
(`claude --plugin-dir /path/to/yardkeeper` to try it in one session); it turns reminders on, and its
skill expects the `yardkeeper` command on your PATH. Use one way or the other, not both.
To install it as a plugin (Claude Code 2.1.275 or later, with git access to the repository):

    /plugin install yardkeeper --marketplace hrmverse/yardkeeper

## Agent judgement

`skills/yardkeeper/SKILL.md` teaches an agent to run the hourly round: read the report, judge the
unclear cases, ask the owning sessions, and bring decisions to you. The agent advises;
only the rules in `yardkeeper/policy.py` decide what is deletable.

## Licence

Apache License 2.0 (see `LICENSE`). Copyright 2026 HrmVerse LLC.
