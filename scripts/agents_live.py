# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""Install into a throwaway home, connect every agent, then ask each real agent program what it sees.

    python scripts/agents_live.py [--require claude,codex,...]

Needs no login or API key. Only the child processes get the throwaway home; yours is not touched.
The home has a space in its name on purpose: many Windows user folders do."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

import fake_model

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = ("claude", "cursor", "codex", "gemini", "copilot", "devin", "opencode")
# program: (arguments that list servers, does listing also start the server and report it connected?)
CHECKS = {"claude": (["mcp", "list"], True), "codex": (["mcp", "list"], False),
          "gemini": (["mcp", "list"], True), "copilot": (["mcp", "list"], False),
          "opencode": (["mcp", "list"], True)}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def run(argv, env, cwd, timeout=180):
    try:
        done = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return done.returncode, ANSI.sub("", done.stdout + done.stderr)


def seen(output, must_connect):
    """The lines that name our server; with must_connect, one of them must say it connected."""
    lines = [line for line in output.splitlines() if "yardkeeper" in line.lower()]
    if not must_connect:
        return bool(lines)
    text = " ".join(lines).lower()
    return "connected" in text and not re.search(r"fail|disconnected|not connected", text)


NOTICE = "Yardkeeper (information from a disk monitor"
POST = "import sys; from yardkeeper import board; board.post(sys.argv[1], sys.argv[2], 'removable', 4)"


def post_notice(env, base, session, item):
    """Queue a reminder for one session, using the installed copy."""
    python = os.path.join(base, ".yardkeeper", "app", *(("Scripts", "python.exe") if sys.platform == "win32"
                                                        else ("bin", "python")))
    code, out = run([python, "-c", POST, session, item], env, base)
    if code:
        raise SystemExit("could not post a test notice: " + out)


def claude_session(program, env, base, failures):
    """A real Claude Code session against the stand-in model: does a queued reminder reach the model,
    and does a Yardkeeper tool run? It uses the settings and server `setup` wrote."""
    model, session = fake_model.Model(), str(uuid.uuid4())
    post_notice(env, base, session, "deadbeef")
    child = dict(env, ANTHROPIC_BASE_URL=model.url, ANTHROPIC_API_KEY="test-key-not-real",
                 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                 ENABLE_TOOL_SEARCH="false")  # otherwise MCP tools wait to be loaded on demand
    child.pop("ANTHROPIC_AUTH_TOKEN", None)
    code, out = run([program, "-p", "hello", "--session-id", session, "--allowedTools", "mcp__yardkeeper"],
                    child, base)
    model.close()
    sent = model.sent()
    checks = {"reminder reached the model": NOTICE in sent and "deadbeef" in sent,
              "tool offered": "mcp__yardkeeper__claims" in sent,
              "tool ran": '"tool_result"' in sent and "untrusted" in sent}
    print("---- claude session (exit %s): %s\n%s" % (code, checks, out.strip()[:800]))
    for request in model.requests:  # what the tool handed back, for the log
        for message in request["body"].get("messages") or []:
            for block in message.get("content") if isinstance(message.get("content"), list) else []:
                if block.get("type") == "tool_result":
                    print("tool_result: " + json.dumps(block.get("content"))[:300])
    print("requests: %s" % [r["path"] for r in model.requests])
    failures += ["claude session: " + name + " NO" for name, good in checks.items() if not good]
    return checks


def hook_command(env, base, agent, failures):
    """Run the reminder command exactly as written in the agent's hooks file, through the shell that
    agent uses: PowerShell on Windows (Cursor and Codex both), a POSIX shell elsewhere."""
    path = os.path.join(base, "." + agent, "hooks.json")
    with open(path, encoding="utf-8") as fh:
        hooks = json.load(fh)["hooks"]
    entry = next(iter(hooks.values()))[0]
    if agent == "codex":
        entry = entry["hooks"][0]
    line = entry.get("commandWindows" if sys.platform == "win32" else "command") or entry["command"]
    session = str(uuid.uuid4())
    post_notice(env, base, session, "cafe0123")
    key = "conversation_id" if agent == "cursor" else "session_id"
    data = json.dumps({key: session, "hook_event_name": "sessionStart", "cwd": base})
    shell = ["powershell", "-NoProfile", "-Command", line] if sys.platform == "win32" else ["/bin/sh", "-c", line]
    done = subprocess.run(shell, input=data, env=env, cwd=base, capture_output=True, text=True, timeout=120)
    good = done.returncode == 0 and "cafe0123" in done.stdout
    print("---- %s hook command: %s (exit %s)\n%s\n%s" % (agent, "delivers" if good else "FAILS", done.returncode,
                                                        line, (done.stdout + done.stderr).strip()[:600]))
    if not good:
        failures.append(agent + " hook command does not deliver the reminder")


def codex_session(program, env, base, failures):
    """A real Codex session against the stand-in model, then the same session resumed with a reminder
    waiting. Hooks run unprompted only because this throwaway home holds nothing but ours."""
    model = fake_model.Model()
    home = os.path.join(base, ".codex")
    config = os.path.join(home, "config.toml")
    with open(config, encoding="utf-8") as fh:
        ours = fh.read()
    with open(config, "w", encoding="utf-8") as fh:
        fh.write('model = "test-model"\nmodel_provider = "standin"\n' + ours +
                 '\n[model_providers.standin]\nname = "standin"\nbase_url = "%s/v1"\n'
                 'wire_api = "responses"\nrequires_openai_auth = false\n' % model.url)
    child = dict(env, CODEX_HOME=home)
    common = [program, "exec", "--skip-git-repo-check", "--dangerously-bypass-hook-trust"]
    code, out = run([*common, "hello"], child, base)
    print("---- codex session 1 (exit %s)\n%s" % (code, out.strip()[-900:]))
    presence = os.path.join(base, ".yardkeeper", "presence.json")
    seen_sessions = []
    if os.path.exists(presence):
        with open(presence, encoding="utf-8") as fh:
            seen_sessions = [k for k, v in json.load(fh).items() if v.get("agent") == "codex"
                             and v.get("cwd") and "hook" not in k]
    mine = [m for m in seen_sessions if m in out] or seen_sessions[-1:]
    checks = {"hook ran": bool(mine), "tool offered": "yardkeeper" in json.dumps(
        [r["body"].get("tools") for r in model.requests])}
    if mine:
        post_notice(env, base, mine[0], "deadbeef")
        code, out = run([*common, "resume", mine[0], "again"], child, base)
        print("---- codex session 2 (exit %s)\n%s" % (code, out.strip()[-900:]))
        checks["reminder reached the model"] = NOTICE in model.sent() and "deadbeef" in model.sent()
    model.close()
    with open(config, "w", encoding="utf-8") as fh:
        fh.write(ours)
    print("---- codex session: %s; requests %s" % (checks, [r["path"] for r in model.requests]))
    for name in ("hook ran", "reminder reached the model"):
        if not checks.get(name):
            failures.append("codex session: " + name + " NO")
    return checks


def cursor_program(program, env, base, failures):
    """Cursor's own command-line agent: approve our server, then ask it for the tools. No login."""
    run([program, "mcp", "enable", "yardkeeper"], env, base)
    listed = run([program, "mcp", "list"], env, base)
    code, out = run([program, "mcp", "list-tools", "yardkeeper"], env, base)
    good = "claims" in out
    print("---- cursor %s\nlist (exit %s): %s\nlist-tools (exit %s): %s" % (
        run([program, "--version"], env, base)[1].strip()[:80], listed[0], listed[1].strip()[:600], code,
        out.strip()[:900]))
    if not good:
        failures.append("cursor does not list the tools")
    return "sees it" if good else "DOES NOT see it"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--require", default="", help="agent programs that must be installed and must see the server")
    required = [a for a in ap.parse_args().require.split(",") if a]
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = tempfile.mkdtemp(prefix="yk live ")
    env = dict(os.environ, HOME=base, USERPROFILE=base, YARDKEEPER_HOME=os.path.join(base, ".yardkeeper"),
               YARDKEEPER_BIN=os.path.join(base, "bin"), APPDATA=os.path.join(base, "AppData", "Roaming"),
               LOCALAPPDATA=os.path.join(base, "AppData", "Local"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        env.pop(name, None)
    exe = os.path.join(base, "bin", "yardkeeper.cmd" if sys.platform == "win32" else "yardkeeper")
    results, failures = {}, []

    code, out = run([sys.executable, os.path.join(ROOT, "install.py"), "--no-connect"], env, base, 600)
    print(out)
    if code:
        raise SystemExit("install failed")
    for agent in AGENTS:
        code, out = run([exe, "setup", agent, "--yes", "--notices"], env, base)
        print(out)
        if code or "not done" in out:
            failures.append("setup " + agent)
    code, out = run([exe, "doctor"], env, base)
    print(out)
    if code or "agent server starts: yes" not in out:
        failures.append("doctor")

    def ask_programs(stage):
        for agent, (args, must_connect) in CHECKS.items():
            program = shutil.which(agent)
            if not program:
                print("---- %s: not installed here" % agent)
                if agent in required and stage == "connected":
                    failures.append(agent + " not installed")
                continue
            version = run([program, "--version"], env, base)[1].strip().splitlines()[:1]
            child = env
            if agent == "codex" and sys.platform == "win32":
                # Codex asks Windows for the user folder and ignores HOME and USERPROFILE
                child = dict(env, CODEX_HOME=os.path.join(base, ".codex"))
            code, out = run([program, *args], child, base)
            print("---- %s %s, %s: %s (exit %s)\n%s" % (agent, version, stage, " ".join(args), code, out.strip()[:1500]))
            if stage == "connected":
                results[agent] = "sees it" if seen(out, must_connect) else "DOES NOT see it"
                if agent in required and not seen(out, must_connect):
                    failures.append(agent + " does not see the server")
            elif results.get(agent) == "sees it" and seen(out, False):
                failures.append(agent + " still lists the server after uninstall")

    # Gemini starts no server from an untrusted folder; trust the throwaway one so it really connects
    with open(os.path.join(base, ".gemini", "trustedFolders.json"), "w", encoding="utf-8") as fh:
        json.dump({base: "TRUST_FOLDER", os.path.realpath(base): "TRUST_FOLDER"}, fh)
    ask_programs("connected")
    sessions = {}
    if shutil.which("claude"):
        sessions["claude"] = claude_session(shutil.which("claude"), env, base, failures)
    if shutil.which("codex"):
        sessions["codex"] = codex_session(shutil.which("codex"), env, base, failures)
    elif "codex" in required:
        failures.append("codex not installed")
    hook_command(env, base, "cursor", failures)
    hook_command(env, base, "codex", failures)
    cursor = shutil.which("cursor-agent")
    if cursor:
        results["cursor"] = cursor_program(cursor, env, base, failures)
    elif "cursor" in required:
        failures.append("cursor-agent not installed")
    code, out = run([sys.executable, os.path.join(ROOT, "install.py"), "--uninstall"], env, base, 600)
    print(out)
    if code or os.path.exists(exe):
        failures.append("uninstall")
    ask_programs("uninstalled")

    shutil.rmtree(base, ignore_errors=True)
    print("\nRESULT " + json.dumps({"platform": sys.platform, "agents": results, "sessions": sessions, "failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
