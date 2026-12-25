# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Configuration and state locations. Everything stays on this machine."""
import os
import tomllib
from dataclasses import dataclass, field


def real(p):
    return os.path.realpath(os.path.expanduser(p))


def home_dir():
    return real(os.environ.get("YARDKEEPER_HOME", "~/.yardkeeper"))


DEFAULT_PROTECTED = [
    "~/Library/Application Support", "~/Library/Keychains", "~/.ssh", "~/.gnupg",
    "~/Library/Developer/CoreSimulator", "~/Library/Developer/CoreDevice",
    "~/AppData/Roaming/Microsoft/Credentials", "~/AppData/Roaming/Microsoft/Protect",
    "~/AppData/Local/Microsoft/Credentials",
]


@dataclass
class Config:
    roots: list = field(default_factory=list)
    protected: list = field(default_factory=list)
    idle_hours: float = 24.0          # worktrees and build output
    orphan_idle_hours: float = 2.0    # build folders whose project is gone
    floor_gb: float = 50.0            # warn when free space is forecast to cross this
    auto_clean: bool = False          # a safety gate: deleting unattended is opt-in
    fetch: bool = False               # network access and repository transport settings: opt in
    remind_every_hours: float = 4.0
    remind_on_stop: bool = True     # deliver a reminder as a session finishes a turn (one extra turn)
    ui_idle_minutes: float = 120.0   # `yardkeeper ui` closes itself after this long without a request (0 = never)
    ui_send_check: str = "password"  # "password" or "none": what sending a note from `yardkeeper ui` needs
    notify_owner: bool = True        # desktop notification when something needs a person
    watch_ask: bool = False           # a safety gate: `yardkeeper watch` sends its fixed notes to every session on its own
    ask_below_gb: float = 30.0        # watch: free disk below this asks every session to commit, merge and clean up
    ask_load_per_core: float = 4.0    # watch: load per core above this asks every session to run fewer workers
    ask_drop_gb: float = 15.0         # watch: free disk falling this much in 30 minutes also asks (while under twice ask_below_gb)
    alarm_below_gb: float = 15.0      # watch: desktop notification when free disk is below this
    ask_every_hours: float = 3.0      # watch: the same request goes to the same session at most this often
    max_load_per_core: float = 3.0    # skip size measurements above this
    size_cache_hours: float = 6.0     # reuse measured sizes
    scratch_size_cache_hours: float = 3.0  # session scratch folders (display-only sizes, never acted on)
    ai_enabled: bool = False          # a safety gate: sending anything to an API is opt-in
    ai_model: str = "claude-opus-5-5"
    derived_data: str = "~/Library/Developer/Xcode/DerivedData"
    claude_dir: str = "~/.claude"
    min_output_mb: float = 100.0      # smaller build folders are not worth listing
    temp_report: bool = True          # list what fills the temp folders (report only, nothing offered for removal)
    temp_roots: list = field(default_factory=list)  # empty: /tmp and the system temp folder
    regenerable: list = field(default_factory=list)  # extra ignored names that can be rebuilt
    remove_commands: dict = field(default_factory=dict)  # repo path -> argv template

    def protected_paths(self):
        return [real(p) for p in DEFAULT_PROTECTED + self.protected]


def check_type(key, value, default):
    """A wrong type must stop the run: a string where a list belongs would be read
    letter by letter and silently widen what may be deleted."""
    strings = lambda v: isinstance(v, list) and all(isinstance(x, str) and x for x in v)
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, float):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
    elif isinstance(default, list):
        ok = strings(value)
    elif isinstance(default, dict):
        ok = isinstance(value, dict) and all(strings(v) for v in value.values())
    else:
        ok = isinstance(value, str) and bool(value)
    if not ok:
        raise ValueError(f"config key {key!r} has the wrong type: {value!r}")


def load(path=None):
    path = path or os.path.join(home_dir(), "config.toml")
    if not os.path.exists(path):
        return Config()
    with open(path, "rb") as fh:
        data = tomllib.load(fh)  # a broken config must stop the run, not be ignored
    unknown = set(data) - set(Config.__dataclass_fields__)
    if unknown:
        raise ValueError(f"unknown config keys: {', '.join(sorted(unknown))}")
    for key, value in data.items():
        check_type(key, value, getattr(Config(), key))
    if data.get("ui_send_check", "password") not in ("password", "none"):
        raise ValueError("config key 'ui_send_check' must be \"password\" or \"none\"")
    cfg = Config(**data)
    cfg.roots = [real(r) for r in cfg.roots]
    cfg.remove_commands = {real(k): v for k, v in cfg.remove_commands.items()}
    return cfg


CANDIDATE_ROOTS = ("projects", "code", "dev", "src", "work", "repos", "Developer", "workspace", "git",
                    "Documents/GitHub", "Documents/code", "source/repos")


def detect_roots(home=None):
    """Folders under home that look like places repositories live: a candidate name that holds
    at least one repository directly inside it. Nothing is read beyond one directory level."""
    home = home or os.path.expanduser("~")
    found = []
    for name in CANDIDATE_ROOTS:
        path = os.path.join(home, *name.split("/"))
        try:
            if os.path.isdir(path) and any(os.path.exists(os.path.join(e.path, ".git"))
                                           for e in os.scandir(path) if e.is_dir(follow_symlinks=False)):
                found.append(real(path))
        except OSError:
            continue
    return found


SAMPLE = """# Yardkeeper configuration
roots = [{roots}]          # folders that hold your repositories
protected = []             # extra paths that must never be touched
idle_hours = 24
orphan_idle_hours = 2
floor_gb = 50
auto_clean = false         # true lets the hourly run delete provably orphaned build folders
fetch = false              # true runs `git fetch` so squash merges are seen sooner
remind_every_hours = 4
remind_on_stop = true      # a session with a pending reminder reads it before it goes idle
notify_owner = true        # desktop notification when something needs you
watch_ask = false          # true lets `yardkeeper watch` (every 5 minutes) send fixed notes to every session when disk or load is bad
ask_below_gb = 30          # watch: free disk below this asks sessions to commit, merge and clean up
ask_load_per_core = 4      # watch: load per core above this asks sessions to run fewer workers
alarm_below_gb = 15        # watch: desktop notification below this
ui_idle_minutes = 120      # the page (`yardkeeper ui`) closes itself after this long unused; 0 keeps it open
ui_send_check = "password" # sending a note from `yardkeeper ui` asks for your account password ("none" to skip)
ai_enabled = false         # true lets `yardkeeper advise` send without asking (costs money on your API account)

# Repositories with their own guarded removal command:
# [remove_commands]
# "~/code/app" = ["make", "-C", "{{repo}}", "worktree-remove", "W={{path}}"]
"""
