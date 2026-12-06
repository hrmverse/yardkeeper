# Plan: Cursor and Windows support (2026-12-06)

Owner decision: both matter for launch.

## Design

```
agent hook / MCP call ──> presence board (sessions-seen.json: id, agent, cwd, last seen)
                                   │
 Claude session files ──┐          ▼
 process list ──────────┴──> sessions list ──> owner_of(item) ──> notices
                                   ▲
 platform layer (system.py) ───────┘   lock · processes · open files · load · scheduler · approval
   posix: fcntl, ps, lsof or /proc, launchd/systemd, sudo
   windows: msvcrt, PowerShell CIM, psutil (optional), Task Scheduler, LogonUser
```

- **Cursor.** Cursor's `sessionStart` and `beforeSubmitPrompt` hooks are documented to accept JSON, but
  forum reports say injected context sometimes never reaches the model. So delivery does not depend on
  the hook: (1) the hook adapter (`yardkeeper hook --agent cursor`) records presence (conversation id and
  workspace root) and prints notices as JSON when Cursor accepts them; (2) the MCP `notices` tool, plus a
  Cursor rule (`.cursor/rules/yardkeeper.mdc`) that tells the agent to call it at the start of a task;
  (3) presence lets the tool tie a worktree to a Cursor session, which process names cannot.
- **Windows.** Same rules, new platform layer. Anything that cannot be established stays "unknown = keep".
  Without `psutil` there is no list of open files or working directories on Windows, so removal offers stay
  off and the tool reports only. With `psutil` (optional extra `yardkeeper[windows]`) the full checks run.
  Approval proves a person by checking the Windows account password with `LogonUserW`.

## Adversarial panel (recorded)

| Voice | Challenge | Answer |
|---|---|---|
| Security | Presence file is writable by any agent: it can claim to be any session and drain its notices | Presence only adds a session to the list; it never lowers a blocker. Notices stay fixed phrases plus an id. |
| Security | Windows password prompt in a console can be scripted by an agent | The agent does not know the password. Same limit as sudo: a hostile same-user agent can bypass the tool. Documented. |
| Reliability | Cursor hook context may be dropped, so users get no notices | MCP tool and rule file are the primary path; hook is best effort. |
| Windows engineer | Junctions, read-only files, long paths, drive letters, case-insensitive paths, files held open | Junction check by reparse-point attribute; rmtree retries after clearing read-only; `\\?\` prefix for long paths; separators normalised before every path comparison; locked file = refusal. |
| Maintainer | Cannot test Windows locally | CI matrix on GitHub Actions (ubuntu, windows, macOS); no Windows claim until it is green. |
| Product | psutil breaks the stdlib-only promise | It is a dependency on Windows only (installed with the package there); the core stays stdlib-only elsewhere. |

## Edge cases

Cursor: two chats in one workspace; chat started before hooks load; hook gets no JSON; hook output must be
pure JSON; stale presence (expire after 12 h); workspace root that is not a git repo; presence for a path
inside a worktree.
Windows: drive letters and UNC paths; junction vs symlink; read-only files during removal; a file held open
(delete fails midway: report PARTIALLY removed); paths over 260 characters; case-insensitive comparison;
no `os.getloadavg`; PowerShell missing or slow; no psutil; task scheduler needs per-user task with no
password; CRLF in git output; `core.hooksPath=/dev/null`.

## Test plan

- Unit tests for each platform function with injected fakes, runnable on every OS.
- Windows-only tests (junction, read-only removal, long path, LogonUser mocked) run on the Windows runner.
- CI matrix on every push: ubuntu, windows, macOS. A POSIX-only test is skipped on Windows only where the
  feature does not exist there (mode bits, `/proc`), never to hide a failure.
- Cursor: hook adapter fed Cursor-shaped JSON; MCP `notices` round trip; rule file present and valid.
