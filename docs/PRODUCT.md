# Product design (v0.1, 2026-12-05)

## Problem
Several coding agents share one machine. Each creates worktrees, build folders,
scratch space and long-running processes. Nobody owns the total, so the disk fills,
and nobody can safely delete anything because nobody knows who still needs it.

Observed on the origin machine in one day: free space between 67 GB and 210 GB; one
session's scratch folder at 113 GB; one repository with 36 worktrees. Most of the
recovery came from *asking the owning session*, not from deleting caches.

## Who
Primary: a developer running 2-10 agent sessions on a laptop or workstation.
Later: small teams with shared build machines or self-hosted runners.

## What already exists (web search 2026-12-05, vendor claims not verified)
Cleanup of agent leftovers is crowded with young tools: Agentdisk, two projects named
agent-cleanup, agent-janitor, clean-worktrees, git-wtclean; GitKraken Desktop lists
agent worktrees. Several already skip live worktrees. Plain cleaning is not a product.

## The wedge: coordination, not cleaning
1. Attribution: which session created this, and is it still alive?
2. Conversation: tell the owner of finished work, accept "still in use", do not nag.
3. Foresight: how fast is the disk falling, what grew, when does it become a problem?
4. Judgement with a hard floor: an agent may investigate and recommend; it cannot widen
   what the rules allow.
None of the three tool pages we read described scheduling, forecasting or two-way coordination.

## Architecture

        hourly timer (launchd / systemd)        no model, no token cost
                      |
    collectors -> evidence -> policy (deterministic, unknown = keep)
    disk, git,                  |
    build folders,       +------+-------------+----------------+
    sessions,            |      |             |                |
    processes         tier 1  tier 2        tier 0          history
                      orphan  needs a       report why       trend, growth,
                      build   person        it is kept       attribution
                         |      |             |                |
                         +------+------ board: claims, notices +--> report
                                               |
                            agent hooks (each session gets its own notices)
                                               |
                         optional smart layer: an agent following skills/groundskeeper/SKILL.md

### Key trade-off: where the intelligence sits
| Option | Cost | Safety | Judgement |
|---|---|---|---|
| An agent loop does everything | tokens every hour, needs an open session | depends on the model | high |
| Rules only | free | predictable | low |
| **Rules decide, agent advises (chosen)** | free hourly; tokens only when asked | rules are the floor | high when needed |

## Principles learned from real incidents
- "Merged and clean" is not "unused": a fresh checkout, a running deploy and a script the
  owner runs by hand all look finished. Require idleness and honour claims.
- Removing a worktree destroys ignored files. `.env`, key folders and release builds hide there.
- Some worktrees are evidence. A lock or claim must protect everything inside.
- `git worktree prune` and automatic git maintenance can erase records someone is holding.
- A reply from a peer agent is not the owner's approval.
- A path under an unplugged drive, or refused by privacy controls, is not "gone".

## v0.1 contents
Built: worktree evidence, rebuildable-folder detection, orphaned Xcode build folders,
agent scratch attribution (Claude Code), process findings (report only), claims, notices
and hook, trend and growth, hourly job files, audit log, guarded removal.

Not built: other agents' session adapters beyond process names; Linux and Windows
verification (Linux job files are generated but untested); caches (npm, uv, Docker,
simulators); MCP server; notification UI; reversible removal; model-written summaries.

## Roadmap
- 0.2: size cache for fast hourly runs; `explain <id>`; quarantine with undo; Linux CI.
- 0.3: MCP server (claim, release, notices, report) so any agent can coordinate; cache cleaners
  that call each tool's own prune command.
- 0.4: team mode for shared runners; optional report page.

## Distribution (owner decisions)
| Question | Options | Recommendation |
|---|---|---|
| Licence and price | open source core; closed; paid only | open source core (MIT or Apache-2.0); charge later for team mode if anyone asks |
| Channel | PyPI via `uvx`/`pipx`; Homebrew; agent plugin marketplace | PyPI first, then a Claude Code plugin bundling hook and skill |
| First platform | macOS; macOS + Linux | macOS, say so plainly |
| Name | "Groundskeeper" is a working name | check PyPI, Homebrew, GitHub and trademarks before publishing |

## How we would know it works
Free space stays above the floor with no manual cleanup for two weeks; zero reports of
lost work; most notices end in "removed" or a clear "still needed"; an hourly run finishes
in under a minute (today it does not: about 2.5 minutes on a loaded 900 GB machine).

## Risks
- One data-loss story ends the product. Keep the unattended scope tiny.
- Session record formats are undocumented and can change; adapters must fail towards keeping.
- Platform vendors may build this in. The cross-agent, whole-machine view is the defence.
