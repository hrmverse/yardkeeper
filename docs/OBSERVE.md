# Observe-only week: 2026-12-05 to 2026-12-12 (this Mac)

Job `dev.yardkeeper.tick`, hourly, runs this working copy. Config and state are in
`~/.yardkeeper`; `auto_clean = false`, `fetch = false`. No agent hook is installed.

Stop it:

    launchctl bootout gui/$(id -u)/dev.yardkeeper.tick
    rm ~/Library/LaunchAgents/dev.yardkeeper.tick.plist

## Measures
1. Wrong "may be removed" calls (target none). Every offer is logged in `~/.yardkeeper/ticks.jsonl`.
2. Run time (`seconds` in the same log; target under 60).
3. How often sessions act on notices cannot be measured this week: the hook is not installed.

## Log
- 15:30 run 1: exit 0, 302 s at load 0.65, 5 offers, nothing removed. Found: a sparse checkout
  reported as 13448 hidden files (over-keeping; fixed), and non-session temp folders listed as
  scratch (noise; fixed).
- 16:38 run 2: exit 0, 301 s at load 1.31, 4 offers, nothing removed. Checked the two build-output
  offers (a worktree named `agent-ac7609…`): ignored by git, nothing modified in 24 h, no database,
  keystore, `.env` or nested repo found outside dependency folders. A gate folder's `node_modules`
  offer from run 1 was withdrawn because the recent-change check could not finish (kept, as designed).
  Run time cause: the same scan at normal priority with a copy of the size cache took 66 s
  (`du` 35 s, `git` 21 s). The job runs at background priority, where a sample `du` took 4.0 s
  against 0.6-0.9 s normal. So measure 2 mostly reflects the low-priority setting. Most of the
  `du` time is session scratch folders, which are re-sized every run. Open: keep background
  priority and restate the target, and/or cache scratch sizes.
- Runs 3-5+ (evening): 138 s, 455 s and 984 s under heavy machine load (load per core up to ~113 at 20:21);
  220 s and 124 s once load fell below 1. No wrong offers seen; nothing removed (auto_clean off).
- 23:55: scratch folder sizes are now cached for 3 h (`scratch_size_cache_hours`), with a test (36 pass).
  Not yet committed (waiting for the owner's say-so for follow-up commits).
- 12-06 ~02:00: renamed Groundskeeper to Yardkeeper (name taken on PyPI and npm; owner chose `hrmverse/yardkeeper`).
  Folder is now `~/projects/yardkeeper`, state `~/.yardkeeper`, job `dev.yardkeeper.tick`. The old job was
  removed and the new one loaded; the old plist is kept at `~/.yardkeeper/old-dev.groundskeeper.tick.plist`.
  History in `ticks.jsonl` carries over. Same settings: auto_clean off, fetch off, no hook.
- 12-06 to 12-08 03:48 (catch-up): 57 runs in all, 0 removed, auto_clean still off. Median run time since 12-06 was
  214 s (longest 644 s, under heavy machine load). The first run with the faster scan took 147 s;
  one run is too few to call it an improvement. No wrong offers seen; the latest run offers 11 items, not re-checked this window.
- 12-08 ~02:40: owner decided to connect Claude Code (tools and reminders) and Cursor on this Mac, so the
  line above that says "no hook" no longer holds. Auto-delete stays off. From now on, sessions may act on
  notices; measure 3 can start being observed.
- 12-08 ~03:00: scans inspect up to four worktrees at once (one under load). Same snapshot, old versus
  new code: 255 items, identical decisions and order. 141 s to 85 s in a profile at background priority.
- 12-08 ~03:40: a live API call of `advise` worked once (about 6 cents, nothing removed).
- 12-11 ~00:00: the owner turned on the round: reminders about unmerged work once its session is idle,
  delivery before Claude Code finishes a turn, and a "Needs you" list with a desktop notification.
  Counts of notices before and after this line are not comparable. Auto-delete stays off. Seen the same
  evening: on an overloaded machine (swap nearly full) one hourly run took more than two hours.
