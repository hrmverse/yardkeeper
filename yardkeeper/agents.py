# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Connect coding agents to Yardkeeper, and disconnect them again.

Rules: touch only Yardkeeper's own entry, keep a copy of any file before the first change, keep the
file's permissions, never write through a symbolic link, and never print what a file already holds
(agent settings often contain tokens). A file that cannot be understood is left alone."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib

NAME = "yardkeeper"
BEGIN, END = "# >>> yardkeeper", "# <<< yardkeeper"
SKILL_MARK = "<!-- written by yardkeeper setup -->"
LABELS = {"claude": "Claude Code", "cursor": "Cursor", "codex": "Codex CLI", "gemini": "Gemini CLI",
          "copilot": "VS Code / GitHub Copilot", "devin": "Devin Desktop (Windsurf)", "opencode": "opencode",
          "antigravity": "Antigravity"}
HOOKABLE = ("claude", "codex", "cursor", "antigravity")  # agents whose hooks can hand a notice to the model


class Skip(Exception):
    """This change cannot be made safely; the message says what to do by hand."""


def command():
    """How to start this copy from any folder: this interpreter and this file, by full path.
    -P keeps the current folder off the import path, so a project cannot shadow a module."""
    return [sys.executable, "-P", os.path.join(os.path.dirname(os.path.abspath(__file__)), "__main__.py")]


def shell_line(argv, windows=None):
    windows = sys.platform == "win32" if windows is None else windows
    return subprocess.list2cmdline(argv) if windows else shlex.join(argv)


def powershell_line(argv):
    """PowerShell runs a quoted path only after its call operator; single quotes are taken literally."""
    return "& " + " ".join("'" + a.replace("'", "''") + "'" for a in argv)


def agent_line(argv, agent):
    """A command an agent's own shell will run. On Windows that shell is PowerShell, except for
    Claude Code, which usually uses bash there."""
    if sys.platform == "win32" and agent != "claude":
        return powershell_line(argv)
    return shell_line(argv)


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def folder(agent):
    """The agent's user-level settings folder."""
    if agent == "claude":
        return os.environ.get("CLAUDE_CONFIG_DIR") or home(".claude")
    if agent == "codex":
        return os.environ.get("CODEX_HOME") or home(".codex")
    if agent == "copilot":
        return os.environ.get("COPILOT_HOME") or home(".copilot")
    if agent == "devin":
        if sys.platform == "win32" and os.environ.get("APPDATA"):
            return os.path.join(os.environ["APPDATA"], "devin")
        return home(".config", "devin")
    if agent == "opencode":
        return home(".config", "opencode")
    if agent == "antigravity":
        return home(".gemini", "config")
    return home("." + agent)


PROGRAMS = {"claude": "claude", "cursor": "cursor", "codex": "codex", "gemini": "gemini",
            "copilot": "copilot", "devin": "devin", "opencode": "opencode",
            "antigravity": "agy"}


def detect():
    # Antigravity makes its shared settings folder only once something is customised
    there = lambda a: os.path.isdir(home(".gemini", "antigravity") if a == "antigravity" else folder(a))
    return [a for a in LABELS if there(a) or shutil.which(PROGRAMS[a])]


# ---- careful file changes

def write_text(path, text):
    """Replace a file atomically, keeping its permissions and a one-time backup."""
    if os.path.islink(path) or os.path.islink(os.path.dirname(path)):
        raise Skip(f"{path} is reached through a symbolic link; change it by hand")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = 0o600
    if os.path.exists(path):
        mode = os.stat(path).st_mode & 0o777
        backup = path + ".yardkeeper-backup"
        if not os.path.lexists(backup):
            with open(path, "rb") as src:
                data = src.read()
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        raise Skip(f"{path} cannot be read; change it by hand")


def read_json(path):
    text = read_text(path)
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        raise Skip(f"{path} is not plain JSON (comments or a typo?); add the entry by hand")
    if not isinstance(data, dict):
        raise Skip(f"{path} does not hold a settings object; add the entry by hand")
    return data


def child(data, key, kind, path):
    value = data.setdefault(key, kind())
    if not isinstance(value, kind):
        raise Skip(f"{path}: '{key}' has an unexpected shape; add the entry by hand")
    return value


def ours(entry):
    """Is this hook entry one that setup wrote (this copy or an earlier one)?"""
    text = json.dumps(entry)
    return "yardkeeper" in text and "hook" in text


class Server:
    """Our entry in a JSON settings file's table of MCP servers."""

    def __init__(self, path, table, entry):
        self.path, self.table, self.entry = path, table, entry
        self.what = f"add the Yardkeeper server to {path}"
        self.thing = f"server entry in {path}"

    def present(self):
        return NAME in (read_json(self.path).get(self.table) or {})

    def apply(self):
        data = read_json(self.path)
        servers = child(data, self.table, dict, self.path)
        if servers.get(NAME) == self.entry:
            return False
        servers[NAME] = self.entry
        write_text(self.path, json.dumps(data, indent=2) + "\n")
        return True

    def remove(self):
        data = read_json(self.path)
        servers = data.get(self.table)
        if not isinstance(servers, dict) or NAME not in servers:
            return False
        del servers[NAME]
        write_text(self.path, json.dumps(data, indent=2) + "\n")
        return True


class Hooks:
    """Notice hooks in a JSON file shaped {"hooks": {event: [entry, ...]}}."""

    def __init__(self, path, events, entry, version=None):
        self.path, self.events, self.entry, self.version = path, events, entry, version
        self.what = f"add reminder hooks ({', '.join(events)}) to {path}"
        self.thing = f"reminder hooks in {path}"

    def apply(self):
        data = read_json(self.path)
        before = json.dumps(data, sort_keys=True)
        if self.version is not None:
            data.setdefault("version", self.version)
        hooks = child(data, "hooks", dict, self.path)
        for event in self.events:
            rows = child(hooks, event, list, self.path)
            rows[:] = [r for r in rows if not ours(r)] + [self.entry]
        if json.dumps(data, sort_keys=True) == before:
            return False
        write_text(self.path, json.dumps(data, indent=2) + "\n")
        return True

    def remove(self):
        data = read_json(self.path)
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            return False
        changed = False
        for event, rows in list(hooks.items()):
            if isinstance(rows, list) and any(ours(r) for r in rows):
                hooks[event] = [r for r in rows if not ours(r)]
                if not hooks[event]:
                    del hooks[event]
                changed = True
        if changed:
            write_text(self.path, json.dumps(data, indent=2) + "\n")
        return changed


class NamedHooks:
    """Antigravity's hooks.json: {name: {event: [handler, ...]}}. Only our own name is touched."""

    def __init__(self, path, events):
        self.path, self.events = path, events
        self.what = f"add reminder hooks ({', '.join(events)}) to {path}"
        self.thing = f"reminder hooks in {path}"

    def apply(self):
        data = read_json(self.path)
        if data.get(NAME) == self.events:
            return False
        data[NAME] = self.events
        write_text(self.path, json.dumps(data, indent=2) + "\n")
        return True

    def remove(self):
        data = read_json(self.path)
        if NAME not in data:
            return False
        del data[NAME]
        write_text(self.path, json.dumps(data, indent=2) + "\n")
        return True


class TomlServer:
    """Codex keeps servers in TOML. Our block sits between two marker lines."""

    def __init__(self, path, argv):
        self.path, self.argv = path, argv
        self.what = f"add the Yardkeeper server to {path}"
        self.thing = f"server entry in {path}"

    def _without(self, text):
        return re.sub(rf"\n?{re.escape(BEGIN)}\n.*?{re.escape(END)}\n", "", text, flags=re.S)

    def _parse(self, text):
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            raise Skip(f"{self.path} has a TOML error; fix it, or add the server by hand")

    def present(self):
        return NAME in self._parse(read_text(self.path)).get("mcp_servers", {})

    def block(self):
        q = json.dumps  # a JSON string is also a valid TOML basic string, backslashes included
        return (f"{BEGIN}\n[mcp_servers.{NAME}]\ncommand = {q(self.argv[0])}\n"
                f"args = [{', '.join(q(a) for a in self.argv[1:])}]\n{END}\n")

    def apply(self):
        text = read_text(self.path)
        rest = self._without(text)
        if NAME in self._parse(rest).get("mcp_servers", {}):
            raise Skip(f"{self.path} already has its own 'yardkeeper' server; left as it is")
        new = (rest if not rest or rest.endswith("\n") else rest + "\n") + ("\n" if rest else "") + self.block()
        if new == text:
            return False
        self._parse(new)  # never leave a file the agent cannot load
        write_text(self.path, new)
        return True

    def remove(self):
        text = read_text(self.path)
        rest = self._without(text)
        if rest == text:
            return False
        write_text(self.path, rest)
        return True


class ClaudeServer:
    """Claude Code's own command registers the server; its state file is not edited by hand."""

    def __init__(self, argv):
        self.argv = argv
        self.what = "register the Yardkeeper server with `claude mcp add --scope user`"
        self.thing = "server registration in Claude Code"

    def _claude(self, *args):
        exe = shutil.which("claude")
        if not exe:
            raise Skip("the `claude` command is not on PATH; run this yourself:\n    "
                       + shell_line(["claude", "mcp", "add", "--scope", "user", NAME, "--", *self.argv]))
        try:
            # from the home folder: a project in the current folder may define its own "yardkeeper" server
            return subprocess.run([exe, "mcp", *args], capture_output=True, text=True, timeout=60, cwd=home())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Skip(f"`claude mcp` did not finish ({type(exc).__name__})")

    def present(self):
        return self._claude("get", NAME).returncode == 0

    def apply(self):
        self._claude("remove", "--scope", "user", NAME)  # replace an older path; fails if absent, fine
        done = self._claude("add", "--scope", "user", NAME, "--", *self.argv)
        if done.returncode:
            raise Skip(f"`claude mcp add` failed: {(done.stderr or done.stdout).strip()[:200]}")
        return True

    def remove(self):
        return self._claude("remove", "--scope", "user", NAME).returncode == 0


class Skill:
    """The instructions that tell an agent how to run a coordination round."""

    def __init__(self, base, agent):
        self.agent = agent
        self.path = os.path.join(base, "skills", NAME, "SKILL.md")
        self.what = f"add the 'yardkeeper' skill at {self.path}"
        self.thing = f"skill at {self.path}"

    def text(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill.md"), encoding="utf-8") as fh:
            body = fh.read()
        run = agent_line(command(), self.agent)  # the agent may not have `yardkeeper` on its PATH
        return body.replace("`yardkeeper ", f"`{run} ").rstrip("\n") + f"\n\n{SKILL_MARK}\n"

    def apply(self):
        old = read_text(self.path)
        if old and SKILL_MARK not in old:
            raise Skip(f"{self.path} was not written by Yardkeeper; left as it is")
        new = self.text()
        if old == new:
            return False
        write_text(self.path, new)
        return True

    def remove(self):
        if SKILL_MARK not in read_text(self.path):
            return False
        os.remove(self.path)
        try:
            os.rmdir(os.path.dirname(self.path))
        except OSError:
            pass
        return True


def steps(agent, notices):
    """The changes that connect one agent. With notices=False no hook is added."""
    argv = [*command(), "mcp"]
    plain = {"command": argv[0], "args": argv[1:]}
    typed = {"type": "stdio", **plain}
    base = folder(agent)
    join = lambda *p: os.path.join(base, *p)
    if agent == "claude":
        run = command()
        entry = {"hooks": [{"type": "command", "command": run[0], "args": [*run[1:], "hook"], "timeout": 5}]}
        out = [ClaudeServer(argv), Skill(base, agent)]
        hooks = Hooks(join("settings.json"), ("SessionStart", "UserPromptSubmit", "Stop"), entry)
    elif agent == "codex":
        line = agent_line([*command(), "hook", "--agent", "codex"], agent)
        entry = {"hooks": [{"type": "command", "command": line, "commandWindows": line, "timeout": 5}]}
        out = [TomlServer(join("config.toml"), argv), Skill(home(".agents"), agent)]
        hooks = Hooks(join("hooks.json"), ("SessionStart", "UserPromptSubmit", "Stop"), entry)
    elif agent == "cursor":
        entry = {"command": agent_line([*command(), "hook", "--agent", "cursor"], agent), "timeout": 5}
        out = [Server(join("mcp.json"), "mcpServers", typed), Skill(base, agent)]
        hooks = Hooks(join("hooks.json"), ("sessionStart", "stop"), entry, version=1)
    elif agent == "antigravity":
        line = agent_line([*command(), "hook", "--agent", "antigravity"], agent)
        handler = [{"type": "command", "command": line, "timeout": 5}]
        out = [Server(join("mcp_config.json"), "mcpServers", plain), Skill(base, agent)]
        hooks = NamedHooks(join("hooks.json"), {"PreInvocation": handler, "Stop": handler})
    elif agent == "gemini":
        out, hooks = [Server(join("settings.json"), "mcpServers", plain), Skill(base, agent)], None
    elif agent == "copilot":
        out, hooks = [Server(join("mcp-config.json"), "mcpServers", {**typed, "tools": ["*"]}), Skill(base, agent)], None
    elif agent == "devin":
        out, hooks = [Server(join("mcp_config.json"), "mcpServers", plain), Skill(base, agent)], None
    elif agent == "opencode":
        entry = {"type": "local", "command": argv, "enabled": True}
        out, hooks = [Server(join("opencode.json"), "mcp", entry), Skill(base, agent)], None
        if os.path.exists(join("opencode.jsonc")):
            out[0] = Manual(f"add a 'yardkeeper' local MCP server to {join('opencode.jsonc')}: {json.dumps(argv)}")
    else:
        raise ValueError(f"unknown agent {agent!r}")
    if notices and hooks:
        out.append(hooks)
    return out


class Manual:
    def __init__(self, text):
        self.what = text

    def apply(self):
        raise Skip(self.what)

    def remove(self):
        return False


def connect(agent, notices, say=print):
    """Apply every step; a step that cannot be done safely is reported, not forced."""
    failed = 0
    for step in steps(agent, notices):
        try:
            say(f"  {'done' if step.apply() else 'already in place'}: {step.what}")
        except (Skip, OSError) as exc:
            say(f"  not done: {exc}")
            failed += 1
    if agent == "codex" and notices:
        say("  one more step in Codex: run /hooks there and trust the Yardkeeper hooks, or they stay off")
    return failed


def disconnect(agent, say=print):
    failed = 0
    for step in steps(agent, True):
        try:
            if step.remove():
                say(f"  removed: {step.thing}")
        except (Skip, OSError) as exc:
            say(f"  not removed: {exc}")
            failed += 1
    return failed


def connected(agent):
    """True, False, or None when it cannot be told."""
    try:
        return steps(agent, False)[0].present()
    except (Skip, OSError, AttributeError):
        return None


def run_setup(only, yes, notices, remove, preview, ask=input, say=print, tty=None):
    """`yardkeeper setup`: find agents, show what would change, change it only with a yes."""
    tty = sys.stdin.isatty() if tty is None else tty
    targets = [only] if only else detect()
    if not targets:
        say("No supported coding agent found. Yardkeeper's reports work without one.\n"
            f"To connect one by name: yardkeeper setup <{' | '.join(LABELS)}>")
        return 0
    if remove:
        if not (yes or (tty and ask("Disconnect Yardkeeper from "
                                    + ", ".join(LABELS[a] for a in targets) + "? [y/N] ").lower().startswith("y"))):
            say("Nothing changed.")
            return 0
        failed = 0
        for a in targets:
            say(LABELS[a])
            failed += disconnect(a, say)
        return 1 if failed else 0
    if notices is None:
        notices = False
        if tty and not preview and not yes and any(a in HOOKABLE for a in targets):
            notices = ask("Should each agent session get short reminders about its own finished work? [y/N] "
                          ).lower().startswith("y")
    say("Yardkeeper would make these changes (files that exist are backed up first):")
    for a in targets:
        say(f"{LABELS[a]}")
        for step in steps(a, notices):
            say(f"  - {step.what}")
    if preview:
        return 0
    if not (yes or (tty and ask("Make these changes? [y/N] ").lower().startswith("y"))):
        say("Nothing changed." + ("" if tty else " Run again with --yes to apply."))
        return 0
    failed = 0
    for a in targets:
        say(LABELS[a])
        failed += connect(a, notices, say)
    say("\nRestart the agents, then check with: yardkeeper doctor\nSee every session and send them notes: yardkeeper ui\nTo undo: yardkeeper setup --remove")
    return 1 if failed else 0
